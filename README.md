# Glasses Relay

Glasses Relay is an MIT-licensed, self-hosted uploader for photos and videos recorded on Meta glasses. It includes a macOS app for iPhone users and a Python folder relay for macOS or Linux. Your cloud account holds the files. The project runs on your computer and has no separate hosted service.

## On-demand Mac backup to Google Drive

Run `python3 batch.py` and then start your iPhone Shortcut. The receiver shows your Mac's active Wi-Fi address. Once the Shortcut finishes, Glasses Relay uploads the batch, verifies each cloud file, and clears verified copies from its private Mac staging folder. See [batch setup](BATCH-IPHONE-SETUP.md).

## Publish this project

See the [GitHub Pages and Google OAuth setup](PUBLISHING.md). The [homepage](docs/index.html), [privacy policy](docs/privacy.html), and [terms](docs/terms.html) are in the Pages source folder.

## Free iPhone setup

**Meta AI → iPhone Photos album → Apple Shortcuts → your Mac or Raspberry Pi → optional cloud copy.** Use the [free setup guide](FREE-IPHONE-SETUP.md). Local backup needs only the built-in Shortcuts app and Python on a machine you already own. The optional rclone worker can send a second copy to available storage on a free cloud account.

## PhotoSync setup without iCloud Photos

Enable **Auto-import media** in Meta AI's Gallery settings and allow Meta AI to save captures to your iPhone's Photos library. Take a test photo and a short test video, leave the powered-on glasses in their charging case with the phone on the saved Wi-Fi and Bluetooth enabled, then check the iPhone's Photos app. Look for both captures in the **Meta AI** album. If they land only in Recents or stay inside Meta AI, save or add them to a dedicated album. That extra step is manual if your Meta AI setup doesn't populate an album automatically.

PhotoSync on the iPhone provides **Autotransfer** from a specific Photos album. Autotransfer requires **PhotoSync Premium**. Give it Photos access, enable Background App Refresh, choose the **Meta AI** album as the source instead of Recents, and choose the charging schedule. Set the transfer time after the glasses usually finish importing. If it asks for a start date, pick one early enough to include the captures you want backed up. Test one photo and one video, then confirm a scheduled transfer while the iPhone is charging. iOS controls the actual background timing.

**Phone → your cloud:** Choose your cloud provider in PhotoSync (for example, Google Drive) and set a dedicated `Meta Glasses` folder. This works without a Mac or Raspberry Pi. Select original or full-size transfer options and disable format conversion where offered.

**Phone → your open-source relay → your cloud:** Use this path for Glasses Relay's content deduplication, persistent retries and remote checksum verification.

1. Install Python 3.10+ and rclone on the Mac and configure a named remote. With Homebrew, run the following on the Mac, then complete the provider's sign-in in `rclone config`.

   ```bash
   brew install python rclone
   rclone config
   rclone mkdir "archive:Meta Glasses"
   ```

2. From the unzipped project folder, install the folder relay. It creates `~/GlassesInbox` and runs at login and once a minute while the Mac is awake and logged in. Use your actual rclone remote name. The PhotoKit app installer is only for the iCloud Photos route below.

   ```bash
   bash macos/install-folder-relay.sh "archive:Meta Glasses"
   ```

3. On the Mac, enable **System Settings → General → Sharing → File Sharing**. Open its details, add `GlassesInbox` as the shared folder, and enable SMB under **Options**. Give an authorized SMB account read/write access to the folder. A dedicated sharing user can be used if the Mac relay user retains read access to incoming files. Keep access on your trusted local network and turn off guest access to the share.
4. On the iPhone, go to **PhotoSync → Settings → Configure → SMB**, enter the Mac's local host name or IP address, authenticate, and select the `GlassesInbox` share. Enable local network access if iOS asks. Choose original format for photos and videos. Set this SMB destination for Autotransfer and select just the Meta AI album. PhotoSync and the Mac must be able to reach each other when the handoff happens.
5. Confirm the safety check with a manual PhotoSync transfer of one photo and a video, then test the scheduled run. Look for both files under `Meta Glasses/originals` at the provider. Keep the originals on the iPhone. The relay leaves files in `GlassesInbox` as well, so that folder needs enough space. After you verify delivery, you can remove copies from the Mac inbox if needed.

Upload errors are recorded in `~/Library/Application Support/GlassesRelay/FolderRelay/errors.log`. To stop the folder relay and release its configuration for a new install, run the following from your Mac account. This keeps its queue and recorded receipts and leaves media in place.

```bash
launchctl bootout "gui/$(id -u)/org.glassesrelay.folder"
mv -i "$HOME/Library/LaunchAgents/org.glassesrelay.folder.plist" \
  "$HOME/org.glassesrelay.folder.plist.disabled"
```

A Raspberry Pi with a local SMB share can serve the same role. Point PhotoSync at that share and run the folder relay using the Linux instructions below.

- [PhotoSync scheduled transfer and album selection](https://www.photosync-app.com/support/ios/answers/how-do-i-automatically-transfer-photos-once-a-day)
- [PhotoSync SMB configuration](https://www.photosync-app.com/support/ios/answers/how-to-transfer-photos-using-smb)
- [Apple's macOS SMB setup](https://support.apple.com/guide/mac-help/share-mac-files-with-windows-users-mchlp1657/mac)

## iPhone and Mac setup with iCloud Photos

1. Enable **Auto-import media** in Meta AI's Gallery settings. On supported Ray-Ban Meta glasses, leave them powered on in the charging case with the phone connected to the saved Wi-Fi and Bluetooth enabled. Allow Meta AI to save to Photos when iOS asks.
2. Turn on iCloud Photos for the same Apple Account on the iPhone and Mac. Shoot one photo and one short video with the glasses. Put them in the case and wait for the imports to sync. Open **Photos on the Mac** and confirm both files appear in the same album, typically **Meta AI** if Meta has created it on your device. Test both formats before relying on the workflow. If captures stay inside Meta AI or appear only in Recents, use Meta AI's share/save control as needed and add them to a dedicated Photos album. Future uploads from that album are still automatic, but getting captures into the album in that setup requires a manual step.
3. On the Mac, install the prerequisites and configure a private destination. Google Drive works as a straightforward first target. S3-compatible storage, OneDrive and WebDAV can also be configured through rclone. In the rclone setup, name the remote `archive`, or substitute your chosen name in the following commands and in the app. The Homebrew commands assume Homebrew is installed.

   ```bash
   xcode-select --install
   brew install python rclone
   rclone config
   rclone mkdir "archive:Meta Glasses"
   ```

   Wait for Apple's Command Line Tools installation to finish before building. Complete the provider sign-in in `rclone config`. To use a separate account, use a distinct remote name. If you password-protect the rclone config, the Mac app cannot interactively unlock it. Use the folder relay with your own secure non-interactive credential setup in that case.
4. In the unzipped project directory, build and open the Mac app locally.

   ```bash
   bash macos/install.sh
   ```

   The app targets macOS 13 or later and builds for the Mac's CPU. The installer signs the app locally and puts it in `~/Applications`.
5. In **Glasses Relay**, grant Photos access, choose the verified album, enter `archive:Meta Glasses` and select **Start Uploading**. All supported files already in that album are eligible for upload. Enable **Open at login** if you want it to resume when you log in. If the app asks for approval, use **System Settings → General → Login Items & Extensions**. You can also add the installed app to your login items there. Leave the Mac awake and logged in for timely uploads. Closing the window leaves the app running. **Pause** takes effect after the current pass.

To confirm the first run, browse `Meta Glasses/originals` in your provider or run `rclone lsf "archive:Meta Glasses/originals" --recursive --files-only`. Download the test video and play it before using the archive as a media source. iCloud sync, the Mac's sleep schedule and availability of optimized Photos originals affect timing. The Mac app asks Photos to download originals on demand. Turn on **Download Originals to this Mac** in Photos if you want full-size copies ready locally and have enough disk space.

## Run the folder relay on a Mac, Raspberry Pi or server

Use this when a device or another app already delivers files to a local folder. A Linux host does not automatically see an iPhone Photos album. For example, use a folder mirrored from a phone by your existing file-sync app. Give the sender a dedicated folder and have it write a temporary file followed by a rename when complete.

Install Python 3.10+ and rclone. Configure the remote under the same OS user that runs the relay.

```bash
mkdir -p "$HOME/GlassesInbox"
python3 relay.py run \
  --source "$HOME/GlassesInbox" \
  --state "$HOME/.local/state/glasses-relay" \
  --remote "archive:Meta Glasses"
```

`once` runs one pass. `status` prints total verified uploads and pending items when the worker is idle. `run` repeats every 30 seconds by default. For startup on Linux, run the same command from a systemd user service with absolute paths, `Restart=on-failure`, and the service enabled for `default.target`. Use one writer per remote prefix and a persistent, private state directory per destination. Reuse the same state when restarting the relay. A different destination requires its own state directory.

## How delivery works

```text
Meta glasses → Meta AI → iPhone Photos → iCloud Photos → Mac Photos
  → selected album → private spool → SQLite queue → rclone → cloud storage
```

- PhotoKit exports original image and video resources. It can include the video component of a Live Photo where available. The relay copies bytes without transcoding or rewriting embedded metadata. Supported extensions are JPEG, HEIC, HEIF, PNG, DNG, MOV, MP4 and M4V. Voice memos and media visible only inside Meta AI are outside the ingest path.
- The app stages complete files in a private inbox. The folder relay also waits for a short settle window and checks whether the file changed while reading it. It stages an independent copy so retrying does not depend on the sender remaining online.
- SHA-256 identifies the content. A persistent SQLite row remembers the first observed filename and destination. Two files with the same bytes become one object for that feed. Different files with the same name get distinct paths. The folder layout is `originals/<hash-prefix>/<sha256>/<filename>`. Names are sanitized for provider portability. To browse media flat, use your provider's search or recursively list/download the originals folder.
- The transfer skips existing cloud objects and checks the remote size and checksum before marking a file delivered. When the provider exposes neither SHA-256 nor MD5, the relay reads the object back to verify SHA-256. That fallback can consume additional data or billable egress. Unverified files stay queued with retry backoff. The Mac app frees its private staging files only after verification. Photos and ordinary watched-folder originals stay in place.
- Selecting another destination or album starts a separate feed. Pending data for the previous selection stays on the Mac. Re-select the previous album and destination to resume that feed. App state, staged data and the last upload log for each feed are under `~/Library/Application Support/GlassesRelay`. The app caps the number of queued files, so an especially large video can still require substantial temporary disk space.

## Troubleshooting

| What you see | Check |
| --- | --- |
| The test photo or video never appears in Mac Photos | Verify Meta AI auto-import, the iPhone Photos library, iCloud Photos on both devices, and album membership. |
| The upload stays pending | Open `last-error.log` for that feed. Check rclone credentials and connectivity. A cloud object that differs from the staged copy needs to be inspected and moved aside before the relay can place the original at that path. |
| The Mac app cannot see your albums | Allow Photos access in System Settings and select **Refresh Albums**. Check that the Mac is using its iCloud-enabled System Photo Library. |
| An expected item is absent from cloud storage after delivery | The relay tracks delivery receipts and is an upload-only archive. It does not continuously monitor the destination for files deleted afterward. Use a fresh destination to rebuild a copy of the selected album. |

## Development and validation

```bash
python3 -m unittest discover -s tests -v
```

The integration tests use the real rclone executable with temporary storage and a loopback WebDAV server. They cover byte preservation, same-name files, duplicate captures, restart and retry, staged cleanup, conflicting remote content and checksum fallback. Before relying on the macOS Photos bridge, perform the photo-and-video test above with the target Mac, iPhone and glasses. Building and validating the Mac app requires macOS.

- [Meta AI gallery migration and device folders](https://www.meta.com/help/ai-glasses/1964061290737893/)
- [Ray-Ban Meta import and auto-import instructions](https://www.ray-ban.com/usa/c/frequently-asked-questions-ray-ban-meta-smart-glasses)
- [iCloud Photos on Mac](https://support.apple.com/guide/photos/use-icloud-photos-phtf5e48489c/mac)
- [Apple's PhotoKit original resource export API](https://developer.apple.com/documentation/photos/phassetresourcemanager/writedata(for:tofile:options:completionhandler:))
- [rclone supported storage providers](https://rclone.org/overview/)
