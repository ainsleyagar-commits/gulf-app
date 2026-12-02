# Hauraki Gulf app preview – live forecast hosting

Files: `index.html` (the app), `forecast.json` (weather, rewritten hourly), `fetch_forecast.py` (fetches Open-Meteo), `.github/workflows/forecast.yml` (runs it every hour).

## Set-up (about 10 minutes, no coding)
1. On github.com click **New repository**. Name it e.g. `gulf-app`, set it **Public** (free Pages + free scheduled runs), leave the other options alone and create it.
2. Click **uploading an existing file**, drag in everything from this folder (including the hidden `.github` folder – if your computer hides it, upload via the Codespaces/“Add file > Create new file” route and type `.github/workflows/forecast.yml`, pasting the contents), then **Commit**.
3. **Settings > Actions > General > Workflow permissions**: choose **Read and write permissions**, Save.
4. **Settings > Pages**: Source = **Deploy from a branch**, Branch = `main`, folder `/ (root)`, Save. The app appears at `https://<your-username>.github.io/gulf-app/` in a minute or two.
5. **Actions** tab > "Update forecast" > **Run workflow**. After it finishes, `forecast.json` is replaced with the live forecast and the app shows "Updated …" instead of the saved-forecast warning.

From then on it refreshes itself every hour.

## Later
- Paid app: add your Open-Meteo key under **Settings > Secrets and variables > Actions > New secret**, name `OPEN_METEO_KEY`.
- Keep the credits for Open-Meteo (CC BY 4.0) and the Earth Science NZ map data in the app.
- The currents and sample places are still fake – not for navigation.
