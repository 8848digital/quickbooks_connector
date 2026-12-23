# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""The HTML pages the OAuth callback shows after connecting."""




def render_error_page(title, message):
    """Render error page HTML"""
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
    <title>QuickBooks Connection Error</title>
    <style>
    body {{
        font-family: Arial, sans-serif;
        text-align: center;
        padding: 50px;
        background-color: #f5f5f5;
    }}
    .container {{
        background: white;
        padding: 30px;
        border-radius: 10px;
        box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        max-width: 500px;
        margin: 0 auto;
    }}
    .error {{
        color: #ff5858;
        font-size: 24px;
        margin-bottom: 20px;
    }}
    .message {{
        margin: 20px 0;
        color: #666;
        background: #fff5f5;
        padding: 15px;
        border-radius: 5px;
        border-left: 4px solid #ff5858;
    }}
    button {{
        background: #ff5858;
        color: white;
        border: none;
        padding: 12px 24px;
        border-radius: 4px;
        cursor: pointer;
        font-size: 16px;
        margin-top: 20px;
    }}
    button:hover {{
        background: #e04a4a;
    }}
    </style>
    </head>
    <body>
    <div class="container">
        <div class="error">❌ {title}</div>
        <div class="message">{message}</div>
        <button onclick="closeWindow()">Close Window</button>
    </div>
    <script>
    function closeWindow() {{
        window.close();
    }}
    </script>
    </body>
    </html>
    """


def render_success_page():
    """Render success page HTML"""
    return """
    <!DOCTYPE html>
    <html>
    <head>
    <title>QuickBooks Connected</title>
    <style>
    body {
        font-family: Arial, sans-serif;
        text-align: center;
        padding: 50px;
        background-color: #f5f5f5;
    }
    .container {
        background: white;
        padding: 30px;
        border-radius: 10px;
        box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        max-width: 500px;
        margin: 0 auto;
    }
    .success {
        color: #2CA01C;
        font-size: 24px;
        margin-bottom: 20px;
    }
    .message {
        margin: 20px 0;
        color: #666;
    }
    button {
        background: #2CA01C;
        color: white;
        border: none;
        padding: 12px 24px;
        border-radius: 4px;
        cursor: pointer;
        font-size: 16px;
        margin-top: 20px;
    }
    button:hover {
        background: #248C16;
    }
    </style>
    </head>
    <body>
    <div class="container">
        <div class="success">✅ Successfully Connected!</div>
        <div class="message">QuickBooks has been connected to ERPNext.</div>
        <div class="message">You can now close this window and return to ERPNext.</div>
        <button onclick="closeWindow()">Close Window</button>
    </div>
    <script>
    function closeWindow() {
        if (window.opener) {
            window.opener.location.reload();
        }
        window.close();
    }
    // Auto-close after 5 seconds
    setTimeout(closeWindow, 5000);
    </script>
    </body>
    </html>
    """
