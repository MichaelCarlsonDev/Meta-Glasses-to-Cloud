# Back up directly to Google Photos

Glasses Relay can send the batch to a Google Photos album with the same iPhone Shortcut. The Mac starts the cloud upload after 10 seconds without another file, or sooner if the Shortcut posts a valid `/v1/finish` request. If the Shortcut declares a file count, the timer cannot complete the batch until all declared files arrive. A Google Drive remote authorizes Drive only. Set up a separate Google Photos remote once.

## Authorize the remote

1. Install a current rclone release. If you installed it through Homebrew, use `brew upgrade rclone`. Use rclone 1.70 or newer for the Photos API changes.
2. In the same Google Cloud project as your Desktop OAuth client, enable the **Photos Library API**. In **Google Auth Platform → Data Access**, add these Google Photos scopes requested by rclone. If the app is in Testing, make sure the account you are signing in with is in **Audience → Test users**.
   
   ```text
   https://www.googleapis.com/auth/photoslibrary.appendonly
   https://www.googleapis.com/auth/photoslibrary.readonly.appcreateddata
   https://www.googleapis.com/auth/photoslibrary.edit.appcreateddata
   ```

   If the Google consent screen uses the Glasses Relay website, publish the updated homepage and privacy policy in `docs` before updating the live OAuth app. The updated policy describes the Photos connection. Follow Google's authorization prompts for your own account.
3. Run `rclone config`. Add a new remote named **Meta to Google Photos** and select **Google Photos** as the backend. Use your **Desktop app** client ID and secret. Leave `read_only` at its default of **false**, skip advanced configuration, and sign in through the browser.
4. Verify that Photos authorization works:

   ```bash
   rclone lsd "Meta to Google Photos:album"
   ```

   An empty listing is normal before the app creates its first album. Let Glasses Relay create the album on first upload. If you already created a same-named album in the Google Photos app, use a distinct album name here so you can tell them apart. Google Photos only lets rclone write to albums created by the OAuth app.

## Run an iPhone batch

From the project folder on your Mac:

```bash
python3 batch.py --remote "Meta to Google Photos:album/Meta Glasses"
```

Run your existing iPhone Shortcut when Terminal tells you the receiver is ready. It needs no changes. Look for **Uploading to Google Photos** and **Google Photos album confirmed** in Terminal. Open **Google Photos → Albums → Meta Glasses** to see the captures. Videos may take a little longer to become playable.

Interactive Terminal shows an updating line with bars for incoming media, cloud uploads, and album verification. The 10-second wait runs quietly between stages. Redirected output uses plain-text status messages. Use `--idle-seconds 60` if the iPhone often takes longer than 10 seconds to start the next file. The clock waits while any file is in flight. Use the [Shortcut count headers](BATCH-IPHONE-SETUP.md#show-the-total-and-check-that-every-item-arrived) if you want the Mac to distinguish a complete batch from a long pause between files.

To send files already staged under the old Drive destination without running the iPhone Shortcut again:

```bash
python3 batch.py --retry \
  --staged-from "Meta to Google Drive:Meta Glasses" \
  --remote "Meta to Google Photos:album/Meta Glasses"
```

Use `--staged-from` only when switching the destination of a staged batch. For files staged under the current Photos destination, retry with the same Photos command and add `--retry`. Files already transferred to Drive and removed from Mac staging are outside this retry. Import those from Drive in the Google Photos web app if you also want them in Photos.

## Originals and optional Drive archive

The Photos API can omit metadata or serve altered media on download, so a visible item in the album cannot serve as byte-for-byte verification. The default Photos-only workflow moves confirmed files from temporary staging into a **local originals archive** and prints its exact path. The iPhone's Photos library is unaffected. Files whose album entry could not be confirmed stay staged for retry. This can also happen if Google deduplicates a file and keeps a different filename from an earlier upload. Check the album and keep the original.

The uploaded Photos filename includes a SHA-256 identifier to help retries match the album entry. The local originals archive preserves the received filename. Google Photos storage counts against your Google account quota.

To remove the temporary Mac copies after uploading **only to Google Photos**, use:

```bash
python3 batch.py --remote "Meta to Google Photos:album/Meta Glasses" --delete-after-photos
```

For files already staged, add `--retry` and use the same destination. If the files were staged under Drive, also add `--staged-from "Meta to Google Drive:Meta Glasses"`. The relay confirms the item is in the destination album and attempts to read it before removing its staged copy. If a video returns a recognized processing response or read-back 404, a second fresh listing must contain the exact digest-based filename before cleanup. Other read-back failures, a missing album item, or changed local files keep the original staged. Use `--photos-ready-wait 180` to retry read-back before accepting an exact album match for those video responses. This check establishes album presence and does not verify the original bytes. Previously retained copies in `photos-originals` are outside batch staging. An empty inbox is removed after successful completion. See the [cross-platform quick start](README.md#quick-start-with-google-photos) for paths and launch commands.

To retain a verified byte-for-byte cloud archive before clearing staging, use your existing Drive archive:

```bash
python3 batch.py --remote "Meta to Google Photos:album/Meta Glasses" \
  --archive-to-drive "Meta to Google Drive:Meta Glasses"
```

This stores a copy in both services and can use more of your quota. The command confirms the Photos album first, then uses the existing Drive checksum verification before cleanup. If either leg fails, unverified files remain staged. Repeat the same command with `--retry` to resume.

- [rclone Google Photos remote and OAuth scopes](https://rclone.org/googlephotos/)
- [Google Photos Library API upload and album permissions](https://developers.google.com/photos/library/guides/upload-media)
- [Import existing files from Google Drive](https://support.google.com/photos/answer/6156103)
