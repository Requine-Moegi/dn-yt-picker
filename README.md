# DN YouTube Picker

A small local app (runs on your PC only, opens in your browser) for songs and albums that
DroppedNeedle (DN) could not get. Version 1.0.1. You load the export from DN's `wanted-export` plugin, the app
searches YouTube and YouTube Music with yt-dlp (no API key), you pick the best match for each song,
and it downloads the audio in its native format (no transcoding), tags it and files it as

    <output folder>/Artist/Album/NN - Title.ext          (Disc N/ subfolders only for multi-disc albums)
    <zips folder>/Artist - Album.zip                       (one zip per album, for DN's upload)

Default folders: `~/Music/DN-YT-Import` and `~/Music/DN-YT-Import-zips` (change them under Settings).

## Install (no sudo)

    ./install.sh            # copies to ~/Applications/dn-yt-picker, makes a venv, installs yt-dlp + mutagen,
                            # adds the menu entry "DN YouTube Picker"

Needs `python3` and `ffmpeg` on the PATH (ffmpeg only copies the audio out of YouTube's container). If
either is missing the script stops and prints the `sudo dnf install ...` line for you to run yourself.
`mpv` is optional: it adds a "Play in mpv" button.

When searches or downloads start failing, run `~/Applications/dn-yt-picker/update-yt-dlp.sh`.

## Use

1. Start **DN YouTube Picker** from the app menu (or `~/Applications/dn-yt-picker/bin/dn-yt-picker`).
   It opens in your browser at http://127.0.0.1:47865 (local only).
2. Get the export from DroppedNeedle (you must be signed in as admin in that same browser):
   - Press **Get export** — opens
     `https://music.bloodstream-cafe.xyz/api/v3/plugins/ext/wanted-export/export`.
     Save the page as `wanted.json` in Downloads (the default name may be `export`).
   - Press **Rebuild export** first if the list looks stale. That opens the same URL with `?refresh=1`,
     which starts a new build. Wait about a minute, then press **Get export** again.
   - The export URL can be changed under Settings.
3. Press **Load newest from Downloads** to import the newest `wanted*.json` in `~/Downloads`, or
   **Open export file…** and choose the file yourself (the plugin's CSV works too). Albums and songs appear on the left.
4. Click an item. Press **Search all tracks** (or Search on one song). Each song shows up to 10 candidates with
   title, channel, length (green/yellow/red against the length DN knows), views, a score, and buttons:
   **Play here** (embedded player), **Play in mpv**, **Open on YouTube**.
5. Pick the best one with the round button. If nothing fits, edit the search text and search again, or paste
   a YouTube / YouTube Music link for that song and press **Use link**. For an album that exists as one
   playlist, paste the playlist link under **Load playlist as candidates**; the playlist's videos become
   candidates for every song. **Pick top match for the unpicked** is a shortcut; check the picks before downloading.
6. Press **Download picked**. Files appear in the output folder, tagged (artist, album artist, album, title, track
   number, disc, year, source link, and MusicBrainz IDs unless you turn that off in Settings), and a zip is made.
   Songs can be picked and downloaded in several rounds; finished songs are not downloaded again.
7. If no track list came with an album, press **Get track list from MusicBrainz**.

The app keeps its list and picks in `~/.local/share/dn-yt-picker/state.json`. It stops itself ten minutes after
you close the tab (if nothing is running), or press Quit.

## Import back into DroppedNeedle

Option A, upload (simplest): in DN open **Downloads**, the **Import** tab, and drop the `.zip` files from the zips
folder on the drop zone (up to 25 files / 8 GB at a time; each zip is one album). DN reads the MusicBrainz IDs in the
tags first, then the artist and album names, and files the album into your library using your naming script.
If an album is left under **Held files**, use **Match** there to pick the album, then import.

Option B, import folder: set an import folder under Settings > Library (a folder on the server that is mounted in the
container and is not a library or download folder), copy the `Artist/Album` folders from the output folder into it, and
DN takes each album once nothing in it has changed for 3 minutes.

Notes: the audio is YouTube's own, usually Opus (`.opus`) or AAC (`.m4a`). DN's quality range may hold such files
for your decision; that is the same "To decide" step as before.
