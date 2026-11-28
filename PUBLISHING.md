# Publish Glasses Relay

Create an empty **public** GitHub repository named `glasses-relay` in the GitHub account or organization that will own the project. GitHub Pages for a public repository is available on GitHub Free. Upload this project's contents at the repository root. If pushing from Terminal, run in the extracted `glasses-relay` folder:

```bash
git init -b main
git add .
git diff --cached --stat
git commit -m "Publish Glasses Relay"
git remote add origin https://github.com/OWNER/glasses-relay.git
git push -u origin main
```

Replace `OWNER` with your GitHub account or organization name. The archive contains release source and documentation. Keep OAuth client secrets, rclone config, upload tokens, and personal media outside the repository.

In GitHub, open **Settings → Pages**. Under **Build and deployment**, select **Deploy from a branch**. Choose **main**, choose **/docs**, and click **Save**. Once GitHub shows the published URL, open the homepage and check that its Privacy policy and Terms links load in a private browser window.

## Google OAuth Branding

In [Google Auth Platform → Branding](https://console.cloud.google.com/auth/branding), select the same project as your rclone OAuth client. Use the public app name **Glasses Relay** to match the homepage. For a default GitHub Pages project site, replace `OWNER` with your actual GitHub username or organization:

| Google field | Value |
| --- | --- |
| Application home page | `https://OWNER.github.io/glasses-relay/` |
| Application privacy policy link | `https://OWNER.github.io/glasses-relay/privacy.html` |
| Application terms of service link | `https://OWNER.github.io/glasses-relay/terms.html` |
| Authorized domains | `OWNER.github.io` if Google accepts the GitHub Pages hostname |

Enter the hostname without a protocol or repository path in Authorized domains. The URLs above assume the repository is named `glasses-relay`. Use the exact URL under **Settings → Pages** if the account uses a custom domain or a different repository name.

Google may require ownership verification of the authorized domain. If Google will not accept or verify the hosted GitHub Pages hostname, publish the same pages under a custom domain you control and verify it in Google Search Console using an account that is an owner or editor of the Cloud project. Use that domain for the URLs and Authorized domains. Do not enter `github.com` or `github.io` by themselves.

Save Branding, then go to [Audience](https://console.cloud.google.com/auth/audience) and check **Publish app**. Google controls publication and may require additional branding or verification steps. For the backup-only setup, the rclone Desktop OAuth client requests `drive.file` and rclone creates the backup folder. For a Google Photos remote, enable the Photos Library API and add the [Photos scopes](GOOGLE-PHOTOS-SETUP.md#authorize-the-remote). The website URL goes in Branding and is separate from the Desktop client's local OAuth callback.

- [GitHub Pages publishing source](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)
- [Google OAuth branding and domain requirements](https://developers.google.com/identity/verification/authentication-policy-compliance)
- [rclone Google Drive setup and scopes](https://rclone.org/drive/)
