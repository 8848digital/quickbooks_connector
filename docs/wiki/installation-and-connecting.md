# Installation and connecting to QuickBooks

Install the app, create an app at Intuit, and connect ERPNext to your QuickBooks Online company.

## 1. Install the app

1. On your bench, get the app and install it on your site:

```bash
bench get-app https://github.com/8848digital/quickbooks_connector
bench --site <your site> install-app quickbooks_connector
bench --site <your site> migrate
```

2. Restart the bench (web, workers and scheduler), so the background jobs run.

**Expected result:** the **QuickBooks Integration** workspace appears in the sidebar, and a **Quickbooks Setting** record exists.

:::note
The app needs ERPNext. Background workers and the scheduler must be running: payments are pushed by a background job, and auto pull, retries and token refresh are scheduled jobs.
:::

## 2. Create the Intuit app

1. Sign in at the Intuit Developer portal and create an app for **QuickBooks Online Accounting**.
2. Under **Keys & credentials**, copy the **Client ID** and **Client Secret**. Use the **Development (sandbox)** keys for a test company, the **Production** keys for your real company.
3. Under **Redirect URIs**, add:

```text
https://<your site>/api/method/quickbooks_connector.api.oauth_callback
```

:::caution
The redirect URI in Intuit and the **Redirect URI** field in ERPNext must be exactly the same, including `https://` and with no trailing slash.
:::

## 3. Fill in Quickbooks Setting

**Go to:** QuickBooks Integration > Quickbooks Setting

1. Enter **Client ID** (`<your client id>`) and **Client Secret** (`<your client secret>`).
2. Enter **Redirect URI**, the same as in Intuit.
3. Select **Environment**: **Sandbox** for a test company, **Production** for the real one.
4. Select **Company**: the ERPNext company that QuickBooks belongs to.
5. For a US company, select **QuickBooks Region** = **US** (section *Region & Sales Tax*).
6. Click **Save**.

## 4. Connect

1. Click **QuickBooks > Connect to QuickBooks**.
2. Confirm. A QuickBooks window opens.
3. Sign in to QuickBooks and pick the company to connect.
4. Click **Connect**.

**Expected result**
- **ERPNext:** **Is Connected** is ticked. **Realm ID (Company ID)**, **QuickBooks Company Name** and **Token Expiry** are filled.
- **QuickBooks:** your app is listed under the company's connected apps.

> 📷 Screenshot: Quickbooks Setting after connecting, with the green "Connected" indicator and the QuickBooks button menu open.

## 5. Test the connection

1. Click **QuickBooks > Test Connection**.

**Expected result:** "Successfully connected to: *your QuickBooks company*". For a US company, **Uses Automated Sales Tax (AST)** is read from QuickBooks at this step. A warning appears if the QuickBooks company country doesn't match **QuickBooks Region**.

Other buttons in the **QuickBooks** menu (shown when connected):

| Button | What it does |
|---|---|
| Refresh Tokens | Gets a new access token now. |
| View Company Info | Shows the QuickBooks company details. |
| Fetch US Tax Codes | US only: lists QuickBooks tax codes to pick the **US Sales Tax Code ID**. |
| Disconnect QuickBooks | Removes the tokens and the connection. |

When not connected, the menu shows **Connect to QuickBooks** and **Validate Settings**.

## 6. How the tokens stay valid

- QuickBooks gives an **access token** valid for about an hour, and a **refresh token** to get the next one.
- Before each call, the connector refreshes the access token if it has less than a minute left.
- An hourly job also refreshes it when less than an hour is left.
- Tokens are stored only in the Password fields of Quickbooks Setting.

:::tip
If calls start failing with token errors, click **Refresh Tokens**, then **Test Connection**. If that fails too, click **Connect to QuickBooks** again.
:::

## Related topics

- [Settings reference](settings-reference.md)
- [Initial setup and first import](initial-setup-and-first-import.md)
- [Troubleshooting](troubleshooting.md)
