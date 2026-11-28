# Glasses Relay

Back up photos and videos from Meta glasses to Google Photos, Google Drive, or a local archive. Run the relay on your own computer and send captures from an iPhone Shortcut. The main workflow uses Apple Photos on the iPhone and works without iCloud Photos, a paid transfer app, or a separate hosted service. Cloud storage is subject to your provider's quota.

[Install Glasses Relay](INSTALLATION.md) · [Set up the iPhone Shortcut](INSTALLATION.md#build-the-iphone-shortcut) · [Recover a batch](INSTALLATION.md#recover-a-batch) · [Publish the project site](PUBLISHING.md)

## What you can do

| Workflow | What it does |
| --- | --- |
| **On-demand Google Photos** | Start the launcher, run the Shortcut, and watch receive, upload, and album verification progress. The launcher clears confirmed staging copies. |
| **On-demand archive** | Send a batch to Google Drive or another rclone storage backend and verify the stored bytes before clearing temporary copies. |
| **Google Photos plus Drive** | Put media in an album for browsing and preserve an independently verified copy in Drive. |
| **Local-only backup** | Run the standalone receiver to save captures on your computer. You can add cloud sync later or keep the archive on disk. |
| **Watched folder** | Upload files that already arrive in a dedicated folder, with content deduplication, a persistent queue, and retry. This can pair with an existing sync app or an optional PhotoSync-to-SMB setup. |
| **Native Mac app** | Follow a selected macOS Photos album using PhotoKit. This optional route is designed for a Mac Photos library synced from the iPhone through iCloud Photos. |

The batch launchers support macOS, Linux (including Raspberry Pi), and Windows. The native app and launch-at-login installers are macOS-only. The batch launcher requires Python 3.10+ and rclone. The standalone local receiver only requires Python.

## Quick start with Google Photos

With Python, rclone, and the Shortcut set up, extract the project and run one of these commands from its folder.

| Platform | Command |
| --- | --- |
| macOS or Linux | `bash run.sh` |
| Windows PowerShell | `.\run.cmd` |

When the terminal says **Listening on**, run the Shortcut and enter the IPv4 address shown. The launchers use `Meta to Google Drive:album/Meta Glasses` by default. **Meta to Google Drive** is the rclone remote's name, and its backend must be **Google Photos**. Use `--remote "gphotos:album/Meta Glasses"` if your Photos remote has a different name. [Full setup and verification](INSTALLATION.md#1-install-python-and-rclone)

## Batch features

- **Network detection.** The launcher binds to one IPv4 address and prints it for the Shortcut. On Mac it prefers the Wi-Fi interface when available and prints the network name when macOS exposes it. Use `--bind` to choose a different local address.
- **Batch completion.** The relay waits quietly for 10 seconds after the last completed transfer. A valid finish request can start the cloud upload sooner. Optional Shortcut count headers let the relay wait for every expected item and display progress against the total.
- **Local batch names.** At the start of the cloud upload, the terminal prints a path such as `Batches/<destination>/Batch-2026-11-28`. The date comes from the computer running the script. Retries reuse that dated folder and the configured Google Photos album keeps its name.
- **Verification and cleanup.** Google Photos cleanup checks an exact album entry and attempts to read it. A processing response or read-back 404 for a video requires a fresh exact album match before cleanup. This confirms album presence. For byte-for-byte preservation, use the verified archive workflow. The iPhone originals are outside the relay's cleanup.
- **Recovery.** Incomplete uploads stay staged. Resume with `bash run.sh --retry` or `.\run.cmd --retry`. When cleanup leaves the batch folder empty, Glasses Relay removes it and keeps the destination's retry state and lock.
- **Media handling.** The relay supports JPEG, HEIC, HEIF, PNG, DNG, MOV, MP4, and M4V. Identical received content is deduplicated by SHA-256. The relay retains the bytes it receives. Export format depends on Apple Shortcuts, and Google Photos may serve a processed rendition.

Use the batch receiver on a trusted local network. HTTP carries the token and files in plaintext, so keep port 8788 off the public internet. The standalone receiver can use TLS with a certificate trusted by the phone. [Network setup and troubleshooting](INSTALLATION.md#troubleshooting)

## Documentation

| Guide | Coverage |
| --- | --- |
| [Installation and operation](INSTALLATION.md) | Prerequisites, Google OAuth, building and testing the Shortcut, launch options, alternate workflows, recovery, and cleanup |
| [Counted Shortcut batches](BATCH-IPHONE-SETUP.md#show-the-total-and-check-that-every-item-arrived) | Optional item count and finish headers |
| [Google Photos behavior](GOOGLE-PHOTOS-SETUP.md) | Verification, retaining local originals, and the optional Drive copy |
| [Local-only iPhone setup](FREE-IPHONE-SETUP.md) | Standalone receiver, iPhone scheduling, and automatic startup on macOS or Linux |
| [Publishing](PUBLISHING.md) | GitHub Pages, homepage and privacy policy URLs, and OAuth branding |

## Development

Run the tests from the repository root. Install rclone to exercise the local-storage and WebDAV integration tests. Google Photos responses are simulated in the test suite.

```bash
python3 -m unittest discover -s tests -v
```

On Windows, use `py -3 -m unittest discover -s tests -v` or `python` if that is how Python is installed. The POSIX rclone shim test requires a POSIX host. The native Photos bridge requires macOS for build and validation.

Glasses Relay is released under the [MIT License](LICENSE).
