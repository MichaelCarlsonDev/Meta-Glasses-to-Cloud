# Install and run Glasses Relay

This guide starts with the on-demand iPhone-to-Google-Photos workflow. It works without iCloud Photos. Start the relay on your computer, then run the Shortcut on your iPhone.

[Requirements](#1-install-python-and-rclone) · [Google Photos](#2-configure-google-photos) · [Shortcut](#build-the-iphone-shortcut) · [First run](#4-test-the-first-batch) · [Recovery](#recover-a-batch) · [Other workflows](#other-workflows)

## 1. Install Python and rclone

Download and extract a release ZIP, or clone the source. Open your terminal in the project directory containing `run.sh`, `run.cmd`, and `batch.py`.

| Platform | Setup | Verify |
| --- | --- | --- |
| macOS | With [Homebrew](https://brew.sh/) installed, run `brew install python rclone`. | `python3 --version` and `rclone version` |
| Linux or Raspberry Pi | Install `python3` with your distribution's package manager. Install current rclone for your CPU from the [Linux install instructions](https://rclone.org/install/). | `python3 --version` and `rclone version` |
| Windows | Use the [Python installer](https://www.python.org/downloads/windows/) with the launcher or Python on PATH. Extract `rclone.exe` and add its directory to PATH, following the [Windows install instructions](https://rclone.org/install/#windows-installation). Open a new terminal after editing PATH. | `py -3 --version` or `python --version`, then `rclone version` |

Use Python 3.10 or later. For Google Photos use a current rclone release, at least 1.70. No Python packages are required for the relay. Use a trusted network on which the phone can reach the computer. Windows Terminal supports the interactive progress display.

## 2. Configure Google Photos

If you already configured rclone, check its current config and remote types in the same terminal you will use for the relay.

```text
rclone config file
rclone listremotes --long
```

Both launchers default to `Meta to Google Drive:album/Meta Glasses`. Reuse the remote if it is listed as **google photos**. A remote with type **drive** sends files to Google Drive. Create a separate Google Photos remote and use `--remote` if that name is already used by Drive.

rclone's config normally lives outside the project. Moving the project folder ordinarily leaves it available. If you selected a custom config, set `RCLONE_CONFIG` in the terminal before running rclone or Glasses Relay. Use an absolute path to the config file.

```bash
export RCLONE_CONFIG="/absolute/path/to/rclone.conf"
```

```powershell
$env:RCLONE_CONFIG = "C:\path\to\rclone.conf"
```

### Create credentials for a new Photos remote

1. In [Google Cloud Console](https://console.cloud.google.com/), select or create a project. In **APIs & Services → Library**, enable **Photos Library API**.
2. Open **Google Auth Platform**. Set up **Branding** with the app name, support email, and developer contact. A personal Google account uses the **External** audience. The **Internal** audience is for eligible Google Workspace projects and organization users.
3. Open **Data Access → Add or remove scopes**. Add the following scopes and save.

   ```text
   https://www.googleapis.com/auth/photoslibrary.appendonly
   https://www.googleapis.com/auth/photoslibrary.readonly.appcreateddata
   https://www.googleapis.com/auth/photoslibrary.edit.appcreateddata
   ```

4. Open **Audience**. If your app is External and in Testing, use **Test users → Add users** to add the Google account that will receive the media. If you plan to publish the OAuth app and Google asks for homepage, privacy, or domain information, see [OAuth branding and GitHub Pages](PUBLISHING.md#google-oauth-branding).
5. Open **Clients → Create client**. Choose **Desktop app** as the application type. Save the client ID and client secret privately for the next section.

The Photos Library API limits the relay to app-created media and albums. Let the relay create its own album on the first batch. If you already created an album manually with the desired name, use a distinct album name to avoid confusion. [Google Photos API changes](https://developers.google.com/photos/support/updates)

### Add and check the remote

Run `rclone config` and choose **New remote**. Follow these prompts.

| Prompt | Enter |
| --- | --- |
| Name | `Meta to Google Drive` to use the bundled launchers as-is, or your chosen name |
| Storage backend | `google photos` |
| Client ID and secret | Your Desktop app credentials |
| Read only | `false` |
| Edit advanced config | `n` |
| Use web browser | `y` when the computer has a usable browser. On a headless host, choose `n` and follow the authorization command rclone prints. |
| Keep remote | Confirm and quit the configuration menu. |

Authorize the Google account you added to the project's test users if applicable. Then verify that rclone can list albums.

```text
rclone lsd "Meta to Google Drive:album"
```

An empty listing without an error is expected with a fresh Photos client. If OAuth later stops working, check the app's audience, client credentials and config path, then run `rclone config reconnect "Meta to Google Drive:"` if prompted to sign in again. Keep the rclone config, OAuth credentials, and iPhone upload token private. [rclone Google Photos setup](https://rclone.org/googlephotos/#making-your-own-client-id)

## 3. Prepare the iPhone

In Meta AI, enable **Auto-import media** if your glasses support it and allow Meta AI to save captures in Photos. Take one photo and one short video. Check **Apple Photos** for both. If the captures stay in the Meta AI gallery, use its share or save control first. If they arrive in Apple Photos outside a dedicated album, add them to an album such as **Meta AI** or **Glasses Test**. The Shortcut filters by the Apple Photos album name.

### Start the computer once and get the upload token

Start the launcher from the project directory.

```bash
bash run.sh
```

On Windows PowerShell:

```powershell
.\run.cmd
```

If your Photos remote has a different name, append `--remote "gphotos:album/Meta Glasses"` to the command and substitute your actual remote name. Write down the IPv4 address shown after **Listening on**. Leave that terminal running and open a second one to read the token.

```bash
cat "$HOME/.config/glasses-relay/upload-token"
```

```powershell
Get-Content "$env:USERPROFILE\.config\glasses-relay\upload-token"
```

The launcher reuses this token on later runs. Each receiver host has its own token. Keep its value out of screenshots, issue reports, and source control.

### Build the iPhone Shortcut

Open **Shortcuts**, create a shortcut, and name it **Upload Meta Glasses**. Add the actions in this order.

| Where | Action and settings |
| --- | --- |
| Before the loop | **Find Photos** → add **Album is** and choose the album you verified. Use a two-item test album for the first batch. |
| Before the loop | **Ask for Input** → set the type to **Text** and the prompt to **Computer IP address**. |
| Loop | **Repeat with Each** → tap its input and choose the **Photos** magic variable from **Find Photos**. |
| Inside the loop | **Get Contents of URL** → tap the URL field, type `http://`, insert the **Provided Input** magic variable, then type `:8788/v1/media`. |
| Inside that request | Expand the action and select **POST**. Add the header **Authorization** with value `Bearer YOUR_UPLOAD_TOKEN`, replacing the placeholder with the actual token. Include one space after `Bearer`. |
| Inside that request | Set **Request Body → File** and choose **Repeat Item** for the file. |

Enter only the host IP when prompted, for example `192.168.1.50`. The finished URL for that address is `http://192.168.1.50:8788/v1/media`. The IP variable is **Text**. If the URL field keeps selecting the current photo, add an explicit **URL** action before the repeat, build the same URL there, and select that action's URL output in **Get Contents of URL**. **Repeat Item** belongs only in the File field. If you selected a different port on the computer, update the URLs in the Shortcut.

<details>
<summary>Shortcut screenshot</summary>

![iPhone Shortcut showing Find Photos, a text IP prompt, Repeat with Each, and a POST with a file body](docs/images/shortcut-setup.png)

</details>

For a batch that reports its total, put **Count** before the repeat and count the **Find Photos** result. Add `X-Media-Count` with that count and `X-Media-Index` with **Repeat Index** to every media request. After **End Repeat**, optionally add a second **Get Contents of URL** action to POST to `http://[Provided Input]:8788/v1/finish` with the same Authorization header and an empty JSON body. Include the same `X-Media-Count` header on the finish request if you counted the batch. The Shortcut must send each item in a counted run. [Count and finish details](BATCH-IPHONE-SETUP.md#show-the-total-and-check-that-every-item-arrived)

## 4. Test the first batch

1. Wait until the computer prints **Listening on**. If the receiver timed out while you built the Shortcut, start it again.
2. Run the Shortcut while the phone is unlocked. Enter the computer's current address and accept Photos and local-network permissions if asked.
3. Watch the receive and cloud progress in the terminal. Without a finish request, the receiver waits quietly for 10 seconds after the last successful file. It waits for in-flight transfers and all declared items. For an uncounted Shortcut whose phone prepares files slowly, set `--idle-seconds 60`.
4. After the relay reports completion, verify the photo and video in **Google Photos → Albums → Meta Glasses**. Videos may take time to become playable. Terminal shows the local dated batch path during upload. By default the launcher removes verified staging copies and removes the dated folder when empty.

## Options and file locations

The launchers accept the same flags. For the full list use `bash run.sh --help` or `.\run.cmd --help`.

| Option | Purpose |
| --- | --- |
| `--bind 192.168.1.50` | Listen on a specific local IPv4 address. Use the address of the computer on the phone's network. |
| `--port 8788` | Change the receiver port. Update the Shortcut if you choose a different value. |
| `--wait 1800` | How long to wait with no upload or an incomplete batch before exiting. |
| `--idle-seconds 10` | Quiet interval before a complete batch moves to cloud upload. |
| `--remote "gphotos:album/Meta Glasses"` | Target a different configured remote or album. |
| `--retry` | Resume staged work without opening the receiver. |
| `--photos-ready-wait 180` | Give an unreadable Photos video extra time for a read-back attempt before applying the exact album-match rule. |

| Platform | Batch state and staging root |
| --- | --- |
| macOS | `~/Library/Application Support/GlassesRelay/Batches` |
| Linux | `$XDG_DATA_HOME/glasses-relay/Batches`, defaulting to `~/.local/share/glasses-relay/Batches` |
| Windows | `%LOCALAPPDATA%\GlassesRelay\Batches` |

Each target gets its own directory below this root. When the cloud upload starts, the relay moves temporary staging into a folder named `Batch-YYYY-MM-DD` and prints its full path. A batch interrupted before that stage can still be under `inbox`. Successfully cleaned uploads leave directory-level state for locking and retry. With local-original retention enabled, preserved media lives in `photos-originals` outside the temporary batch.

## Recover a batch

If cloud upload or verification fails, fix the reported error and retry using the same destination and mode.

```bash
bash run.sh --retry
```

```powershell
.\run.cmd --retry
```

Use `--staged-from "OLD_REMOTE:OLD_PATH"` with `--retry` only when using a different destination than the one under which the media was staged. For example, this can recover files previously sent to the local staging area for `archive:Meta Glasses`.

`--retry` uploads the files already received. If an interrupted counted batch has missing iPhone items, resend the missing media in a subsequent batch after recovering what was staged. Keep the phone originals until you have checked delivery.

For Photos cleanup, a missing exact album match, a changed local file, or an unexpected read-back error leaves the file staged. A video processing response or read-back 404 can clear staging only after a new listing confirms the exact album entry. This is an album presence check. If preserving original bytes matters, select the Drive archive or local-originals mode below.

## Other workflows

### Google Drive or another storage archive

Run `rclone config`, create an `archive` remote with your provider's backend, and authorize it. For Google Drive, choose **Google Drive** as the backend. If you use your own Desktop OAuth client, enable the **Google Drive API** in its project and authorize the Drive scope you select in rclone. For a dedicated backup folder, `drive.file` limits rclone to app-created files and folders. Let rclone create the folder. See the provider instructions for account-specific options. [rclone Google Drive setup](https://rclone.org/drive/) · [rclone providers](https://rclone.org/overview/)

```bash
rclone mkdir "archive:Meta Glasses"
python3 batch.py --remote "archive:Meta Glasses"
```

On Windows, use `py -3 batch.py --remote "archive:Meta Glasses"` or `python` if you installed without the launcher. Verified files appear under `originals/<hash-prefix>/<sha256>/<filename>` within the archive. Continue using the same Shortcut. Add `--retry` to the same command for recovery.

### Keep local originals or make a second cloud copy

For a Photos album and a local copy of the original received files, run the Python entry point without the launcher's cleanup flag.

```bash
python3 batch.py --remote "Meta to Google Drive:album/Meta Glasses"
```

For both a Photos album and a verified Drive archive, configure a separate Google Drive remote called `archive`, then run:

```bash
python3 batch.py --remote "Meta to Google Drive:album/Meta Glasses" --archive-to-drive "archive:Meta Glasses"
```

Use the same mode and options on retry. On Windows, replace `python3` with `py -3` or `python`. For a dual upload, the relay confirms the album entry and verifies the archive copy before clearing staging. [Google Photos recovery and verification details](GOOGLE-PHOTOS-SETUP.md)

### Local-only receiver

Start the standalone receiver with the computer's real LAN address. It saves to `~/GlassesRelayInbox` by default. On Windows, that directory is under your user home. Replace `python3` with `py -3` or `python` as needed.

```bash
python3 receive.py --bind 192.168.1.50
```

Use the same media POST in the Shortcut and omit the batch finish request. The receiver keeps files on disk until you manage them yourself. Its optional hash lookup can skip previously stored content. The local-only guide also covers TLS, iPhone scheduling, macOS launch-at-login, and Linux systemd setup. [Standalone receiver and scheduling](FREE-IPHONE-SETUP.md)

### Watched folder and optional PhotoSync

Use a dedicated folder populated by your sync app or another sender. Configure rclone as the computer account that will run the relay, then run:

```bash
mkdir -p "$HOME/GlassesInbox"
python3 relay.py run --source "$HOME/GlassesInbox" --state "$HOME/.local/state/glasses-relay" --remote "archive:Meta Glasses"
```

Use `once` for a single pass or `status` to inspect the queue while the worker is idle. On Windows, create the inbox in your user folder, run with `py -3` or `python`, and pass explicit Windows paths for `--source` and `--state`. Keep persistent state outside the watched folder. Use a separate state directory for each destination. If you control the sender, have it write to a temporary filename and rename when finished. The folder relay keeps source files in place.

On macOS, run `bash macos/install-folder-relay.sh "archive:Meta Glasses"` to install a login job using `~/GlassesInbox`. It runs at login and periodically while the Mac is awake and logged in. See `~/Library/Application Support/GlassesRelay/FolderRelay/errors.log` if a run fails. To stop it and disable future launches while preserving media and state, run:

```bash
launchctl bootout "gui/$(id -u)/org.glassesrelay.folder"
mv -i "$HOME/Library/LaunchAgents/org.glassesrelay.folder.plist" "$HOME/org.glassesrelay.folder.plist.disabled"
```

For the optional PhotoSync route, share the watched inbox using SMB on your trusted LAN with guest access disabled. In PhotoSync, add the SMB host and authenticated share, select the glasses album, and choose original-quality transfers. Test a manual photo and video transfer first. PhotoSync Autotransfer requires PhotoSync Premium. [PhotoSync SMB guide](https://www.photosync-app.com/support/ios/answers/how-to-transfer-photos-using-smb) · [PhotoSync scheduled transfers](https://www.photosync-app.com/support/ios/answers/how-do-i-automatically-transfer-photos-once-a-day)

### Native macOS Photos bridge

1. Use macOS 13 or later. Enable iCloud Photos under the same Apple Account on iPhone and Mac. Verify one glasses photo and one video in the intended album in the Mac's System Photo Library.
2. Install Apple's Command Line Tools with `xcode-select --install`. Install Python and rclone as above, configure an archive remote, and check that you can list its destination. The app needs to access the rclone configuration without prompting for an interactive password.
3. Run `bash macos/install.sh`. It builds and signs the app locally, then puts it in `~/Applications`.
4. Open **Glasses Relay**, grant Photos access, choose the album, enter `archive:Meta Glasses`, and select **Start Uploading**. Enable **Open at login** if you want it to resume when you log in.
5. Verify a test export under `Meta Glasses/originals` in the provider. Leave the Mac awake and logged in for timely upload. **Pause** takes effect after the current pass. Read the feed's `last-error.log` under `~/Library/Application Support/GlassesRelay` if an upload remains queued.

The bridge requests original PhotoKit resources. It can include the paired video for a Live Photo when available. Downloading optimized originals, iCloud sync and sleep can affect timing. [iCloud Photos on Mac](https://support.apple.com/guide/photos/use-icloud-photos-phtf5e48489c/mac)

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| **No URL specified** or **can't convert Photo Media to URL** | Build the URL from **Provided Input** or the explicit **URL** action. Use **Repeat Item** for the File body. |
| **Could not connect to the server** | Check **Listening on**, use the current local address and port, and confirm both devices can reach each other. Guest Wi-Fi isolation, firewalls, and VPN routing can prevent access. On Mac check **System Settings → Network**, on Linux run `ip -4 addr`, and on Windows run `ipconfig`. Try `--bind` if the selected address is wrong. |
| **401 Invalid upload token** | Check that Authorization contains exactly `Bearer ` followed by the host's token. |
| **Port already in use** | Stop the earlier receiver or select another port and update the Shortcut. |
| **Configure remote first** or **wrong backend** | Run `rclone config file` and `rclone listremotes --long` in the same terminal. Use the remote's exact name and the appropriate backend. Check `RCLONE_CONFIG` if you use a custom config. |
| **Count does not match** | Confirm that each loop iteration sends its one-based **Repeat Index**, that both requests use the same count, and that the loop sends every item. |
| **File stays staged** | Read the error in the terminal. Check authorization, quota, album visibility, or the reported verification failure. Fix the error and retry with the same options. |

To test network access while the receiver is listening, use **Get Contents of URL** with method **GET** and the same Authorization header at `http://COMPUTER_IP:8788/v1/health`. An authenticated request returns `{"ok":true}`. A plain Safari visit sends no Authorization header, so a 401 there can confirm that your phone reached the server. Keep the receiver private to your LAN.

For repository publication, GitHub Pages, and Google OAuth branding, see the [publishing guide](PUBLISHING.md).
