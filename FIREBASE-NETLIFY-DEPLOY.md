# Firestore and Netlify deployment

## Active data path

- The FastAPI backend uses the Firestore database in Firebase project `expense-tracker-dbf30`.
- The app's 14 collection names are preserved using reserved marker documents, which the app ignores. A fresh account now owns a personal workspace plus `Home & Household` and `Freelance Studio`; the additional workspaces have 48 clearly labeled demo transactions and 10 December budgets.
- Firestore client rules deny direct reads and writes. The API uses the Firebase Admin SDK service account and checks the signed-in user's workspace membership before returning or changing finance data.
- The old PostgreSQL Docker volume is preserved as a local snapshot. It is not started by default and is not connected to the app. It still contains the original records; start it only for inspection with `docker compose --profile legacy-db up -d db`.

## Local Docker

1. Copy `.env.example` to `.env` and set a long random `JWT_SECRET`.
2. Set `FIREBASE_ADMIN_KEY_PATH` to the supplied service-account JSON path. Keep that file outside this repository; `.gitignore` excludes service-account JSON files.
3. Run `docker compose up --build -d` and open `http://127.0.0.1:8080`.
4. Check `http://127.0.0.1:8000/api/health`; it should report `provider: firebase-firestore` and `database: connected`.

## Free plan limits

The Firebase project is on the Spark plan with no billing account attached. Firestore provides a limited daily free quota; usage beyond that quota is rejected until the quota resets. Keep an eye on Firestore's Usage page. Do not enable billing for this project. See [Firestore pricing](https://firebase.google.com/docs/firestore/pricing) and [Firestore quotas](https://firebase.google.com/docs/firestore/quotas).

The current SQL-compatibility adapter evaluates some filters in the API, so a cold query can read the whole relevant collection. A five-second process cache reduces repeat reads and is invalidated on API writes. This is suitable only while the dataset and traffic remain small; check Firestore Usage and optimize high-volume queries before inviting many users.

## Netlify frontend and free API service

Netlify hosts the static frontend. The full app also needs the FastAPI backend; an API running on a developer's computer at `localhost` cannot serve a public Netlify site. The `render.yaml` Blueprint deploys the API as a native Python service, so Docker Desktop and your PC do not need to stay on. Penny stores app data in Firestore, not on Render's ephemeral disk. Render's free services sleep after 15 idle minutes and can take about a minute to wake. See [Render's free service limits](https://render.com/docs/free).

To deploy:

1. Connect this repository to Render and create the service from `render.yaml`. It uses the native Python runtime and the free plan; it does not build or run Docker.
2. In the Render API service settings, add the supplied Firebase Admin JSON as a secret file named `firebase-adminsdk.json`. Never commit it or expose it as a frontend variable.
3. Set `ALLOWED_ORIGINS` and `APP_BASE_URL` to the Netlify site's exact HTTPS origin. Keep `COOKIE_SECURE=true`. Add an SMTP provider only if production password-reset emails are needed; without SMTP, recovery mail is disabled.
4. Connect the repository to Netlify. The build defaults `PENNY_API_ORIGIN` to `https://penny-firestore-api.onrender.com`, matching the Render service name in `render.yaml`. If Render assigns a different URL, set `PENNY_API_ORIGIN` in Netlify's environment variables to that HTTPS URL (no trailing slash). Netlify's build creates its `/api/*` proxy.
5. After deploy, test registration, login, a transaction write/read, and logout from the Netlify domain. Check Render's health endpoint and Firebase Firestore Usage.

The source is pushed to the configured GitHub repository. Neither a Netlify site URL nor a Render API URL is present in this checkout, so a public deployment has not been created. No Cloud Run, Cloud SQL, Data Connect, or paid Firebase resources are part of this setup.
