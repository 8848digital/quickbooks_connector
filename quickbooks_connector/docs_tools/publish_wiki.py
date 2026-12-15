"""Publish the user guide in docs/wiki/ to the Frappe Wiki (Wiki app v3).

    bench --site <site> execute quickbooks_connector.docs_tools.publish_wiki.run

docs/wiki/ is the source of truth: one Markdown file per page and
_sidebar.json with the space, the groups and the page order. The script
creates or updates:

- the Wiki Space (matched by route), published, readable by logged-in users
  only (a space with no Guest role row is closed to guests in Wiki v3);
- one group (Wiki Document, is_group) per sidebar group, under the space's
  root group, matched by route;
- one page per Markdown file, matched by route <space>/<group>/<file name>.

A page's title is its first "# " line, which is removed from the body (the
Wiki prints the title itself). Links to other pages ("payment-entry.md",
"payment-entry.md#anchor") become their Wiki routes, and images under
docs/wiki/images/ are uploaded as public files. Only changed documents are
saved, so a re-run with no edits changes nothing. Pages of the space that
are no longer in the sidebar are unpublished, never deleted.
"""

import hashlib
import json
import os
import re

import frappe

SPACE_DOCTYPE = "Wiki Space"
DOC_DOCTYPE = "Wiki Document"
LINK = re.compile(r"\]\((?!https?://|/|#|mailto:)([^)#\s]+\.md)(#[^)\s]*)?\)")
IMAGE = re.compile(r"!\[([^\]]*)\]\((images/[^)\s]+)\)")


def docs_path():
	return os.path.realpath(os.path.join(frappe.get_app_path("quickbooks_connector"), "..", "docs", "wiki"))


def run(path=None):
	path = path or docs_path()
	with open(os.path.join(path, "_sidebar.json")) as f:
		sidebar = json.load(f)

	space = ensure_space(sidebar["space"])
	space_route = space.route
	routes = {}
	for group in sidebar["groups"]:
		for page in group["pages"]:
			routes[page] = f"{space_route}/{group['slug']}/{slug_of(page)}"

	summary = {"created": [], "updated": [], "unchanged": [], "unpublished": []}
	wanted, group_names = set(), []
	for g_index, group in enumerate(sidebar["groups"]):
		group_name = upsert(space, {
			"route": f"{space_route}/{group['slug']}",
			"title": group["title"],
			"slug": group["slug"],
			"is_group": 1,
			"parent_wiki_document": space.root_group,
			"sort_order": g_index,
		}, summary)
		group_names.append(group_name)
		for p_index, page in enumerate(group["pages"]):
			title, body = read_page(os.path.join(path, page))
			body = rewrite_links(body, routes)
			body = upload_images(body, path, space.name)
			route = routes[page]
			wanted.add(route)
			upsert(space, {
				"route": route,
				"title": title,
				"slug": slug_of(page),
				"is_group": 0,
				"parent_wiki_document": group_name,
				"sort_order": p_index,
				"content": body,
			}, summary)

	# only pages under this guide's groups: pages added by hand elsewhere in the space are left alone
	for name, route in frappe.get_all(DOC_DOCTYPE, filters={"parent_wiki_document": ["in", group_names],
			"is_group": 0, "is_published": 1}, fields=["name", "route"], as_list=True):
		if route not in wanted:
			frappe.db.set_value(DOC_DOCTYPE, name, "is_published", 0)
			summary["unpublished"].append(route)

	frappe.db.commit()
	print(f"Wiki Space '{space.space_name}': /{space_route}")
	for key in ("created", "updated", "unchanged", "unpublished"):
		print(f"  {key}: {len(summary[key])}")
	return {"space": space.name, "route": space_route, **{k: len(v) for k, v in summary.items()}}


# ------------------------------------------------------------------ space


def ensure_space(spec):
	name = frappe.db.get_value(SPACE_DOCTYPE, {"route": spec["route"]})
	if name:
		space = frappe.get_doc(SPACE_DOCTYPE, name)
	else:
		space = frappe.new_doc(SPACE_DOCTYPE)
		space.route = spec["route"]
	guest_rows = [r for r in space.get("roles") or [] if r.role == "Guest"]
	changed = space.is_new() or space.space_name != spec["name"] or not space.is_published or guest_rows
	space.space_name = spec["name"]
	space.is_published = 1
	# logged-in users only: no Guest row (Wiki v3 has no allow_guest flag)
	space.set("roles", [r for r in space.get("roles") or [] if r.role != "Guest"])
	if space.is_new():
		space.insert(ignore_permissions=True)
	elif changed:
		space.save(ignore_permissions=True)
	return frappe.get_doc(SPACE_DOCTYPE, space.name)


# ------------------------------------------------------------------ documents


def upsert(space, values, summary):
	"""Create or update the Wiki Document at values["route"]; returns its name."""
	values = {**values, "wiki_space": space.name, "is_published": 1}
	name = frappe.db.get_value(DOC_DOCTYPE, {"route": values["route"], "is_group": values["is_group"]})
	if not name:
		doc = frappe.get_doc({"doctype": DOC_DOCTYPE, **values})
		doc.insert(ignore_permissions=True)
		summary["created"].append(values["route"])
		return doc.name
	doc = frappe.get_doc(DOC_DOCTYPE, name)
	changed = {k: v for k, v in values.items() if str(doc.get(k) if doc.get(k) is not None else "") != str(v)}
	if changed:
		doc.update(changed)
		doc.save(ignore_permissions=True)
		summary["updated"].append(values["route"])
	else:
		summary["unchanged"].append(values["route"])
	return doc.name


def slug_of(filename):
	return os.path.splitext(os.path.basename(filename))[0]


def read_page(file_path):
	with open(file_path) as f:
		text = f.read()
	lines = text.splitlines()
	for i, line in enumerate(lines):
		if line.startswith("# "):
			title = line[2:].strip()
			body = "\n".join(lines[:i] + lines[i + 1:]).strip() + "\n"
			return title, body
	frappe.throw(f"{file_path}: the page has no '# Title' line")


def rewrite_links(body, routes):
	def replace(match):
		target, anchor = match.group(1), match.group(2) or ""
		route = routes.get(os.path.basename(target))
		if not route:
			frappe.throw(f"Link to {target}, which is not in _sidebar.json")
		return f"](/{route}{anchor})"

	return LINK.sub(replace, body)


def upload_images(body, path, space_name):
	def replace(match):
		alt, rel = match.group(1), match.group(2)
		file_path = os.path.join(path, rel)
		with open(file_path, "rb") as f:
			content = f.read()
		digest = hashlib.sha1(content).hexdigest()
		existing = frappe.db.get_value("File", {"content_hash": digest, "is_private": 0}, "file_url")
		if not existing:
			file = frappe.get_doc({
				"doctype": "File",
				"file_name": f"quickbooks-wiki-{os.path.basename(rel)}",
				"is_private": 0,
				"content": content,
				"attached_to_doctype": SPACE_DOCTYPE,
				"attached_to_name": space_name,
			})
			file.insert(ignore_permissions=True)
			existing = file.file_url
		return f"![{alt}]({existing})"

	return IMAGE.sub(replace, body)
