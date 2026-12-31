# ReSeek: putting it on Vercel

1. In VS Code: Source Control > Publish to GitHub > **private** repository.
   Check that `.env`, `media` and `venv` are not in the file list.
2. vercel.com: sign in with GitHub > Add New > Project > import the repository > Deploy.
   The first deploy may fail until steps 3 and 4 are done.
3. Project > Storage: add **Neon** (region Singapore) and **Blob** (**Private**, Singapore).
4. Project > Settings > Environment Variables:
   - `GEMINI_API_KEY` : your new key
   - `DJANGO_SECRET_KEY` : a long random text
   - `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` : only for real reset emails
   - Neon adds `DATABASE_URL`. Blob should add `BLOB_READ_WRITE_TOKEN`; add it if missing.
   - Do not set `DJANGO_DEBUG`.
5. Create the tables. In the VS Code terminal (venv active), paste the Neon connection string:

       $env:DATABASE_URL="paste-neon-connection-string"
       python manage.py migrate
       python manage.py createsuperuser
       Remove-Item Env:DATABASE_URL

6. Deployments > Redeploy, then test the live site.
