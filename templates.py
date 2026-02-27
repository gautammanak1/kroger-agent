"""HTML templates for OAuth callback pages."""

OAUTH_SUCCESS = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Signed In - Kroger Agent</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: linear-gradient(135deg, #0066a1 0%, #004d7a 100%);
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 20px;
        }
        .card {
            background: white;
            border-radius: 16px;
            padding: 40px;
            max-width: 420px;
            text-align: center;
            box-shadow: 0 20px 60px rgba(0,0,0,0.2);
        }
        .icon { font-size: 64px; margin-bottom: 16px; }
        h1 { color: #0066a1; font-size: 24px; margin-bottom: 12px; }
        p { color: #555; line-height: 1.6; font-size: 15px; }
        .tip { background: #f0f9ff; border-radius: 8px; padding: 16px; margin-top: 24px; font-size: 14px; color: #333; }
        .link { display: inline-block; margin-top: 16px; color: #0b5cab; text-decoration: none; font-weight: 600; }
    </style>
</head>
<body>
    <div class="card">
        <div class="icon">✅</div>
        <h1>Successfully Signed In</h1>
        <p>You're now connected to Kroger. Your confirmation has been sent to your chat.</p>
        <p class="tip">Redirecting you back to your ASI chat now. This window will close automatically when possible.</p>
        <a id="chat-link" class="link" href="__CHAT_URL__">Return to chat</a>
    </div>
    <script>
        (function () {
            var chatUrl = "__CHAT_URL__";
            var chatLink = document.getElementById("chat-link");
            if (chatLink) {
                chatLink.href = chatUrl;
            }

            function redirectToChat() {
                window.location.href = chatUrl;
            }

            function hardCloseWindow() {
                // Browser-specific close attempts; some browsers only allow close for script-opened tabs.
                try { window.close(); } catch (e) {}
                try { window.open("", "_self"); } catch (e) {}
                try { window.close(); } catch (e) {}
                try { window.location.replace("about:blank"); } catch (e) {}
                try { window.close(); } catch (e) {}
            }

            try {
                if (window.opener && !window.opener.closed) {
                    try {
                        window.opener.location.href = chatUrl;
                    } catch (e) {}
                    hardCloseWindow();
                    setTimeout(function () {
                        hardCloseWindow();
                    }, 200);
                    setTimeout(function () {
                        hardCloseWindow();
                    }, 800);
                    return;
                }
            } catch (e) {}

            try {
                var chatBase = new URL(chatUrl).origin + "/chat/";
                if (document.referrer && document.referrer.indexOf(chatBase) === 0) {
                    window.location.href = document.referrer;
                    return;
                }
            } catch (e) {}
            redirectToChat();
        })();
    </script>
</body>
</html>"""

OAUTH_ERROR = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Error - Kroger Agent</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: linear-gradient(135deg, #c0392b 0%, #922b21 100%);
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 20px;
        }
        .card {
            background: white;
            border-radius: 16px;
            padding: 40px;
            max-width: 420px;
            text-align: center;
            box-shadow: 0 20px 60px rgba(0,0,0,0.2);
        }
        .icon { font-size: 64px; margin-bottom: 16px; }
        h1 { color: #c0392b; font-size: 24px; margin-bottom: 12px; }
        p { color: #555; line-height: 1.6; font-size: 15px; }
    </style>
</head>
<body>
    <div class="card">
        <div class="icon">❌</div>
        <h1>Authentication Error</h1>
        <p>{error}</p>
    </div>
</body>
</html>"""

OAUTH_HOME = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Kroger Agent - OAuth</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: linear-gradient(135deg, #0066a1 0%, #004d7a 100%);
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 20px;
        }
        .card {
            background: white;
            border-radius: 16px;
            padding: 40px;
            max-width: 420px;
            text-align: center;
            box-shadow: 0 20px 60px rgba(0,0,0,0.2);
        }
        h1 { color: #0066a1; font-size: 22px; margin-bottom: 12px; }
        p { color: #555; line-height: 1.6; font-size: 15px; }
    </style>
</head>
<body>
    <div class="card">
        <h1>🛒 Kroger AI Agent</h1>
        <p>OAuth callback endpoint. Sign in with Kroger through the chat to get started.</p>
    </div>
</body>
</html>"""
