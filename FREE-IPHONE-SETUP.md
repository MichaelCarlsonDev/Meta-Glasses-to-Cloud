# Free iPhone uploads for Meta glasses

Use Apple's Shortcuts app to send captures from one album over your home Wi-Fi. The receiving software is included here and runs on Python 3.10+ on a Mac or Raspberry Pi. The receiver saves files on your own disk. Add the optional rclone step for a second copy in your own cloud account. If you use a personal Google account, its free allowance is up to 15 GB shared with Drive, Gmail, and Photos.

## 1. Check the Meta import on your iPhone

Enable **Auto-import media** in the Meta AI app and allow it to save media to Photos. Take one new photo and one short video, then leave the powered-on glasses in the case with your iPhone on its saved Wi-Fi and Bluetooth enabled. Check the iPhone **Photos** app for a **Meta AI** album containing both captures. Use the precise album name you see.

If Meta AI only saves them inside its own gallery, use its share/save control to get them into Photos first. If they arrive in Photos but outside a dedicated album, add them to an album you create. Shortcuts can filter by that album. These steps are manual whenever your Meta AI version does not populate the album automatically. Avoid using Recents as the source, since that would include other photos and videos.

## 2. Start the receiver

On a Mac, find the local IP in **System Settings → Network → Wi-Fi → Details → TCP/IP**. On a Pi, run `hostname -I` and choose the IPv4 address for the home network. The iPhone and host need to be on the same reachable network.

From the unzipped project directory, run the following with your actual host IP:

```bash
python3 receive.py --bind 192.168.1.50
```

The receiver creates a private `~/GlassesRelayInbox` folder and listens on port 8788. In a second Terminal window, get your upload token:

```bash
cat "$HOME/.config/glasses-relay/upload-token"
```

HTTP carries the token and media without encryption. Use the HTTP setup only on a trusted home network. Keep the port off the public internet, and keep the token private. If your home network includes untrusted devices, use `--tls-cert` and `--tls-key` with a certificate the iPhone already trusts and a matching server name or IP. For a locally issued certificate, review Apple's instructions before trusting the CA on your phone. The receiver also works through a private encrypted network that allows the iPhone to reach the host.

You can verify the receiver with this command from the host on a trusted network:

```bash
curl --fail -H "Authorization: Bearer $(cat "$HOME/.config/glasses-relay/upload-token")" \
  http://192.168.1.50:8788/v1/health
```

The response is `{"ok":true}`. If the iPhone cannot connect, verify that the host is awake, its address is current, your firewall allows the receiver on the home network, and the Wi-Fi is not isolating clients.

## 3. Build the Shortcut

On the iPhone, create a shortcut named **Back Up Meta Glasses**. Build and run it once while the iPhone is unlocked to accept Photos, local-network and connection prompts. Use the Shortcut's magic variables where a table entry shows `[brackets]`.

| Order | Action | Setting |
| --- | --- | --- |
| 1 | **Text**, then **Set Variable** | Store the receiver base URL, for example `http://192.168.1.50:8788`, in `Receiver`. |
| 2 | **Text**, then **Set Variable** | Store `Bearer YOUR_TOKEN` in `Authorization`. Include the space after `Bearer`. |
| 3 | **Find Photos** | Filter **Album is Meta AI** (or your actual album). Leave **Limit** off. Start with an album containing only the test photo and video or set a temporary date filter. |
| 4 | **Repeat with Each** | Repeat over the results of **Find Photos**. Keep steps 5–9 inside the repeat. |
| 5 | **Generate Hash** | Choose **SHA256** and pass **Repeat Item**. |
| 6 | **Get Contents of URL** | URL `[Receiver]/v1/media/[Hash]`, method **GET**, header `Authorization: [Authorization]`. |
| 7 | **Get Dictionary Value**, then **If** | Read the `present` key from step 6. Add the upload actions inside the **Otherwise** branch of **If present is true**. |
| 8 | **Get Name**, then **URL Encode** | Pass **Repeat Item** to Get Name, and URL-encode the result for `X-Filename`. If you skip this step, the receiver can infer photos and videos in common formats from their file headers. |
| 9 | **Get Contents of URL** | URL `[Receiver]/v1/media`, method **POST**. Header `Authorization: [Authorization]`. If you used step 8, also set `X-Filename: [URL Encoded Text]`. Set **Request Body → File** and choose **Repeat Item** as the file. |

The hash lookup is an optimization. If generating a hash on your iPhone fails, or if a second run sends the photo again because Shortcuts materializes different bytes for hashing than for upload, remove steps 5–7 and place the POST directly inside the repeat. The receiver hashes the actual body and stores identical bytes only once regardless of the name. With hash lookup removed, use a recent-date filter for large albums to limit repeated transfers. For a long outage or old footage, run a one-time backfill with the date filter disabled.

Avoid **Convert Image** or **Encode Media** actions. The receiver preserves exactly the file bytes Shortcuts sends. Verify the photo format, metadata and full video duration from your device since iOS controls what Shortcuts exports from Photos. The local archive uses `~/GlassesRelayInbox/<first two SHA-256 characters>/<SHA-256>/<filename>` and only exposes complete uploads to the cloud worker.

## 4. Put it on a schedule

In Shortcuts, open **Automation**, add a **Time of Day** trigger, choose **Daily**, then pick **Run Immediately** when offered and run **Back Up Meta Glasses**. Choose a time after the glasses normally finish importing and when the phone and receiver are on the home network. A **Charger → Is Connected** automation is an alternative, but can fire before Meta AI finishes importing. In the Shortcut's details, enable **Allow Running When Locked** if iOS offers it.

Test the automation while locked with a short video, then try your maximum-length glasses clip. iOS controls when a background Shortcut runs and how long it may run. If the lock-screen run stops early, rerun manually while unlocked. Subsequent runs can skip already-received content. Keep the receiver running during the schedule. For larger collections, use a recent-date filter for the daily run and keep a manual backfill copy of the Shortcut with the filter removed.

### Keep the Mac receiver running at login

After the manual test, stop the foreground receiver with **Control-C**. Install its login job with your actual Mac IP:

```bash
bash macos/install-receiver.sh 192.168.1.50
```

The job runs while the Mac is awake and logged in and writes to `~/Library/Application Support/GlassesRelay/Receiver/receiver.log`. If your router changes the Mac IP, update the Shortcut and reinstall the receiver with the new IP. A DHCP reservation on your router makes the address stable. To stop it and remove its login schedule, unload the job and move the plist out of LaunchAgents. The archive and token stay in place.

```bash
launchctl bootout "gui/$(id -u)/org.glassesrelay.receiver"
mv -i "$HOME/Library/LaunchAgents/org.glassesrelay.receiver.plist" \
  "$HOME/org.glassesrelay.receiver.plist.disabled"
```

On a Pi, put the unzipped project in `~/glasses-relay` and save the following as `~/.config/systemd/user/glasses-receiver.service`. Use the Pi's actual LAN IP. The service retries startup if the address is briefly unavailable.

```ini
[Unit]
Description=Glasses Relay iPhone receiver

[Service]
ExecStart=/usr/bin/python3 %h/glasses-relay/receive.py --bind 192.168.1.50
Restart=on-failure
RestartSec=20

[Install]
WantedBy=default.target
```

Run `systemctl --user enable --now glasses-receiver.service`. To keep it running after SSH disconnects and start it at boot, enable lingering for your account with `sudo loginctl enable-linger "$USER"`. View logs with `journalctl --user -u glasses-receiver.service`.

## 5. Optional second copy in free cloud storage

Install rclone only if you want a cloud copy and run `rclone config` to connect your own cloud account. For Google Drive, name the rclone remote `archive` or substitute your own remote name.

On the Mac:

```bash
bash macos/install-folder-relay.sh "archive:Meta Glasses" "$HOME/GlassesRelayInbox"
```

On a Raspberry Pi or another Linux host:

```bash
python3 relay.py run --source "$HOME/GlassesRelayInbox" \
  --state "$HOME/.local/state/glasses-relay" --remote "archive:Meta Glasses"
```

The extra cloud worker verifies files before recording delivery. A full cloud account leaves files on the host with cloud uploads queued for retry. If you only need local storage, leave the cloud worker out. The receiver alone records complete files locally. Keep the inbox separate from the relay state and preserve the receiver's local archive if you rely on Shortcut hash lookups to skip media.

- [Apple Shortcuts HTTP requests and file bodies](https://support.apple.com/guide/shortcuts/request-your-first-api-apd58d46713f/ios)
- [Apple Shortcuts album filters](https://support.apple.com/guide/shortcuts/add-filter-parameters-to-find-and-filter-actions-apdbdab3433f/ios)
- [Apple Shortcuts personal automations](https://support.apple.com/guide/shortcuts/add-automations-apdfbdbd7123/ios)
- [Apple's guide to certificate trust on iOS](https://support.apple.com/en-us/102390)
- [Google account storage allowance](https://support.google.com/googleone/answer/6374270)
