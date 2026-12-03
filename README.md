# DN YouTube Picker

A small local app (runs on your PC only, opens in your browser) for songs and albums that
DroppedNeedle (DN) could not get. Version 1.1.0.

It signs in to your DroppedNeedle as you, loads the Wanted list by itself, lets you pick a YouTube
source for each song, and writes one zip per album or single, ready to drop on DN's Import tab.

Default zip folder: `~/Music/DN-YT-Import-zips`. The app listens only on `127.0.0.1`.

## Install (no sudo)

    ./install.sh            # copies to ~/Applications/dn-yt-picker, makes a venv, installs yt-dlp + mutagen,
                            # adds the menu entry "DN YouTube Picker"

Needs `python3` and `ffmpeg` on the PATH. If either is missing the script stops and prints the
`sudo dnf install ...` line for you to run yourself. `mpv` is optional: it adds a "Play in mpv" button.

When searches or downloads start failing, run `~/Applications/dn-yt-picker/update-yt-dlp.sh`.

## First time

1. Start **DN YouTube Picker** from the app menu (or `~/Applications/dn-yt-picker/bin/dn-yt-picker`).
   It opens in your browser at http://127.0.0.1:47865 (local only).
2. Open **Settings** and enter:
   - **DroppedNeedle address:** `https://music.bloodstream-cafe.xyz` (this is already filled in).
   - **Admin username** and **password:** the same account you use to sign in to DroppedNeedle as an
     admin (the same one the wanted-export plugin uses). The export route is admin-only.
   - Leave the other fields as they are unless you want a different zips folder.
3. Press **Save and load list**. The username and password are stored only in
   `~/.config/dn-yt-picker/credentials.json`, mode 0600. They are never shown back, never logged,
   and never uploaded.

If the public address ever fails, you can try the LAN address of the DroppedNeedle container host
instead (`http://192.168.0.46:8688`) — only if that port is reachable from this PC.

## Day to day

1. Open the app. It loads the current Wanted list from DroppedNeedle by itself. Press **Refresh list**
   if you want it to ask DroppedNeedle to rebuild first. **Open export file…** is only a fallback if
   you already have a saved `wanted.json`.
2. Click an album or song, then **Search all tracks**. Each song shows candidates with title, channel,
   length, views, a score, and **Play here**, **Play in mpv**, and **Open on YouTube**.
3. Pick the best match for each song (or paste a link). Then press **Download picked as zip**.
4. The audio stays in YouTube's native format (usually `.opus`, no transcoding), is tagged, and goes
   into one zip: `~/Music/DN-YT-Import-zips/Artist - Album.zip`. The zip's top folder is
   `Artist - Album` (with `Disc N/` only for multi-disc albums). Loose files are not left behind.
   Singles get their own zip. The zip path is shown on the item, with **Open folder**.
5. In DroppedNeedle, open **Downloads → Import** and drop the zip on the drop zone (up to 25 files /
   8 GB at a time). DN reads MusicBrainz tags first, then names. If an album is held, use **Match**.

The app keeps picks in `~/.local/share/dn-yt-picker/state.json` (no password). It stops itself ten
minutes after you close the tab (if nothing is running), or press Quit.
