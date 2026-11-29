// Local dashboard default (server.py on :3761 serves web/ under /static/).
// The Vercel build (deploy/vercel/build.py) overwrites this file: SLATE_DATA_BASE from env, PUBLIC_MODE=true.
// PUBLIC_MODE=false keeps the private page (Kalshi/Pinnacle/signals). Anything but an explicit false is treated as public.
// For local testing only, slate.html?public=1 previews public mode (honoured only while PUBLIC_MODE is false).
window.SLATE_DATA_BASE = "/static/";
window.SLATE_LOGO = "/static/logo.png";
window.PUBLIC_MODE = false;
