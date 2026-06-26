# Bing Rewards Desktop

An Electron + FastAPI desktop console for managing local Microsoft/Bing Rewards account runs. It wraps the upstream `upstream/bingZDH.py` Selenium workflow with a desktop UI, account import, task queue, logs, point snapshots, proxy-pool support, and runtime settings.

> Use this project only for accounts and environments you are authorized to operate. Review the relevant service terms before using automation.

## Features

- Electron desktop UI for account management, settings, task queue, logs, and point history.
- Local FastAPI backend on `127.0.0.1:8765`.
- SQLite storage for accounts, settings, task runs, logs, and point snapshots.
- TXT/CSV/XLSX/JSON account import.
- Selenium real-run mode using the upstream `bingZDH.py` workflow.
- Dynamic proxy pool support for API providers that return `ip:port` or `ip:port:user:pass`.
- Proxy auth support for providers such as KDL/KuaiDaili.
- Proxy preflight validation for required Bing/Microsoft Rewards targets.
- China market defaults for Bing Rewards pages.
- Batch search strategy: search 8 times, then check points; up to 5 batches per account.
- Stop button and runtime cleanup on app exit.

## Project Layout

```text
backend/      FastAPI backend, SQLite repository, task manager, automation wrapper
desktop/      Renderer HTML/CSS/JS
electron/     Electron main/preload process
upstream/     Upstream Selenium automation script
data/         Local runtime database and logs; ignored by Git
release/      Electron build output; ignored by Git
```

## Requirements

- Windows 10/11
- Node.js 18+
- Python 3.11+
- Google Chrome installed
- Python packages from `backend/requirements.txt`

Install Python dependencies:

```powershell
cd backend
python -m pip install -r requirements.txt
```

Install Node dependencies:

```powershell
npm install
```

## Development

Start the desktop app:

```powershell
npm start
```

Start only the backend:

```powershell
cd backend
python -m uvicorn app.run:app --host 127.0.0.1 --port 8765
```

Run backend tests:

```powershell
npm run test:backend
```

Check JavaScript syntax:

```powershell
node --check electron\main.js
node --check electron\preload.js
node --check desktop\renderer.js
```

## Account Import

TXT format:

```text
email@example.com----password
another@example.com----password
```

CSV/XLSX headers:

```text
email,password,group,enabled,note,network_group,expected_ip,ip_note
```

Legacy JSON format:

```json
{
  "group1": [
    {
      "email": "your_email@example.com",
      "password": "your_password"
    }
  ]
}
```

## Proxy Pool

The proxy API field accepts provider extract URLs that return either plain text or JSON. Supported proxy formats include:

```text
ip:port
ip:port:user:pass
```

For KDL/KuaiDaili private proxies, keep the proxy protocol as `http`. An HTTP proxy can still access HTTPS websites through CONNECT tunneling. If the provider returns only `ip:port`, fill in the proxy username and password fields in the app settings.

Required proxy validation targets:

```text
https://www.bing.com
https://login.live.com
https://rewards.bing.com
```

`https://account.microsoft.com` is treated as a diagnostic target and does not block a proxy test.

## Packaging

Create a Windows portable build:

```powershell
npm run dist
```

Output goes to:

```text
release/
```

Current package mode bundles the Electron app and Python source files, but it still expects Python and the backend Python dependencies to be available on the target machine. A fully standalone build would require packaging the backend with PyInstaller or a similar tool.

If `electron-builder` fails while extracting `winCodeSign` because Windows cannot create symbolic links, enable Developer Mode or run the build from an elevated terminal.

## Runtime Data

Do not commit local runtime files. The repository ignores:

- `data/`
- `account.txt`
- `release/`
- `node_modules/`
- Python caches and test temp directories

The app stores Chrome runtime profiles and proxy-auth extensions under:

```text
%LOCALAPPDATA%\BingRewardsDesktop\runtime
```

## Security Notes

- Account passwords are stored locally for automation use. Protect your local database and account files.
- Do not commit real account files, API links, proxy secrets, or SQLite databases.
- The app does not bypass CAPTCHA, account locks, or manual verification prompts.
- Proxy provider API tokens often expire; regenerate provider URLs when proxy acquisition returns token-expired errors.
