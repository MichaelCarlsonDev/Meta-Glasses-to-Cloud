# On-demand iPhone-to-Drive backup on Mac

For direct album uploads, see [Google Photos setup](GOOGLE-PHOTOS-SETUP.md).

Install Python 3.10+ and rclone. Run `rclone config`, create a Google Drive remote named `archive`, and use the `drive.file` scope for a new backup folder that rclone creates. The quickest check is `rclone mkdir "archive:Meta Glasses"` followed by `rclone lsd archive:`. The folder may hold uploads from multiple batches.

From the project folder, run:

```bash
python3 batch.py
```

The command detects the Mac's current Wi-Fi interface and IPv4 address, prints the SSID when macOS exposes it, and binds only to the detected address. If your Mac connects through Ethernet, or the Wi-Fi detection fails, pass `--bind YOUR_LAN_IPV4`. Use this on a trusted home network. The default connection between your iPhone and the Mac uses HTTP. The Mac and iPhone must be able to reach each other. Stop a prior Glasses Relay receiver if port 8788 is busy.

Set up the Shortcut once using the upload action from [the free iPhone setup](FREE-IPHONE-SETUP.md). Run the Shortcut by hand after starting the Mac command. If you want to enter the address each time, add **Ask for Input** with type **Text** before **Repeat with Each**, and use its output for the host portion of both URLs. Ensure the repeat block still takes the output of **Find Photos**.

1. Inside the repeat block, send **Repeat Item** as the **File** request body to `POST http://MAC_IP:8788/v1/media`. Use the Authorization header `Bearer YOUR_UPLOAD_TOKEN`. Read the `stored` key from the response with **Get Dictionary Value**, then stop the Shortcut if it is false or missing.
2. Optionally, after **End Repeat**, send `POST http://MAC_IP:8788/v1/finish` with the same Authorization header and an empty JSON body to start the cloud transfer immediately. Otherwise, the Mac starts it after 10 seconds without another upload. The timer never runs during active transfers. Use `--idle-seconds 60` for a longer pause. The Mac reports when the cloud upload and cleanup are complete.

## Show the total and check that every item arrived

To have the Mac independently check the total and display progress like **Receiving file 2/12**, add these Shortcut settings. The countdown cannot close a counted batch while items are missing.

1. Before **Repeat with Each**, insert **Count** set to count **Items**. Set its input to the **Photos** output from **Find Photos**. Confirm that **Repeat with Each** still uses that **Photos** output as its input.
2. In the upload request inside the loop, add a header named `X-Media-Count`. For its value, select the magic variable from **Count**. Add another header named `X-Media-Index` and use **Repeat Index** as its value. Keep **Repeat Item** in the File field.
3. In the finish request after **End Repeat**, add `X-Media-Count` with the same **Count** variable. Keep `Authorization` on both requests. The Mac refuses to start the cloud upload if any item is missing.

Use this with an upload request for every item in the loop. If you added a hash lookup that skips already-present items, remove that skip branch for the counted workflow. The receiver still deduplicates identical files. If a counted run is interrupted and you want to resend the entire album, restart the Mac batch first. Use `--retry` only if you want to upload what is already staged without another iPhone transfer.

Terminal shows the current iPhone file and periodic byte progress for larger files. Then it shows **Uploading to cloud**, per-file rclone progress, and **Cloud verified** after each successful check. The count of cloud files can be smaller than the count of iPhone items when identical files were deduplicated.

The receiver reuses the existing local token at `~/.config/glasses-relay/upload-token`. It checks cloud file sizes and checksums, then removes verified copies from its own temporary Mac folder. iPhone originals and files from previous local-only backups stay in place. If network access, verification, or quota prevents completion, the remaining files are kept on disk. Retry without sending the album again:

```bash
python3 batch.py --retry
```

On macOS, batch staging lives under `~/Library/Application Support/GlassesRelay/Batches`. Terminal prints the full local `Batch-YYYY-MM-DD` path when the cloud upload starts. The folder survives incomplete uploads for `--retry` and is removed when cleanup leaves it empty. Terminal displays the outcome and the script requests a macOS notification after successful verification. The Mac's notification settings control whether that notification appears.
