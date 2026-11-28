# On-demand iPhone-to-Drive backup on Mac

Install Python 3.10+ and rclone. Run `rclone config`, create a Google Drive remote named `archive`, and use the `drive.file` scope for a new backup folder that rclone creates. The quickest check is `rclone mkdir "archive:Meta Glasses"` followed by `rclone lsd archive:`. The folder may hold uploads from multiple batches.

From the project folder, run:

```bash
python3 batch.py
```

The command detects the Mac's current Wi-Fi interface and IPv4 address, prints the SSID when macOS exposes it, and binds only to the detected address. If your Mac connects through Ethernet, or the Wi-Fi detection fails, pass `--bind YOUR_LAN_IPV4`. Use this on a trusted home network. The default connection between your iPhone and the Mac uses HTTP. The Mac and iPhone must be able to reach each other. Stop a prior Glasses Relay receiver if port 8788 is busy.

Set up the Shortcut once using the upload action from [the free iPhone setup](FREE-IPHONE-SETUP.md). Run the Shortcut by hand after starting the Mac command. If you want to enter the address each time, add **Ask for Input** with type **Text** before **Repeat with Each**, and use its output for the host portion of both URLs. Ensure the repeat block still takes the output of **Find Photos**.

1. Inside the repeat block, send **Repeat Item** as the **File** request body to `POST http://MAC_IP:8788/v1/media`. Use the Authorization header `Bearer YOUR_UPLOAD_TOKEN`. Read the `stored` key from the response with **Get Dictionary Value**, then stop the Shortcut if it is false or missing.
2. After **End Repeat**, send `POST http://MAC_IP:8788/v1/finish` with the same Authorization header and an empty JSON body. The Mac starts cloud transfer after this request. This response confirms local receipt and the Mac reports when the cloud upload and cleanup are complete.

The receiver reuses the existing local token at `~/.config/glasses-relay/upload-token`. It checks cloud file sizes and checksums, then removes verified copies from its own temporary Mac folder. iPhone originals and files from previous local-only backups stay in place. If network access, verification, or quota prevents completion, the remaining files are kept on disk. Retry without sending the album again:

```bash
python3 batch.py --retry
```

Batch staging lives under `~/Library/Application Support/GlassesRelay/Batches`. Terminal displays the outcome and the script requests a macOS notification after successful verification. The Mac's notification settings control whether that notification appears.
