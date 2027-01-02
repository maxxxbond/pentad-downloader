<div align="center">

<h1>
<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/lockup.svg">
<img src="docs/assets/brand/lockup-on-light.svg" alt="Pentad Download" height="72">
</picture>
</h1>

**Paste a link. Keep the file.**

A video, a reel, a song, a gallery, a PDF: Download saves what the link points at.<br>No accounts, no site keys, nothing running in the background.

[![License: GPL-3.0-only](https://img.shields.io/badge/license-GPL--3.0--only-869677)](LICENSE)
[![Extension for Pentad](https://img.shields.io/badge/extension%20for-Pentad-869677)](https://github.com/maxxxbond/pentad)
[![Uses yt-dlp and gallery-dl](https://img.shields.io/badge/uses-yt--dlp%20%C2%B7%20gallery--dl-869677)](#how-it-works)

![The Download tool with a queue: one link waiting, one at 62 percent, one that wants a sign-in and one finished](docs/assets/download.png)

[Install](#install) · [How it works](#how-it-works) · [Settings](#settings) · [The family](#the-pentad-family)

If Download saves you a hunt through ad-filled converter sites, a ⭐ helps other people find it.

</div>

Download is an extension for [Pentad](https://github.com/maxxxbond/pentad) and lives inside it.

- **In the left menu:** paste or drop links, choose **Everything** or **Sound only**, press **Download**. The queue under it shows each link's progress and then opens the file or its folder. Downloads keep going when the menu closes.
- **In Spotlight:** type `dl` and a link, or just `download` with a link in the clipboard. Enter downloads it, Tab offers the sound alone. A notification says when it is done, with **Open** and **Show in folder**.

## How it works

The work is done by programs that read the pages themselves, tried in this order:

1. [yt-dlp](https://github.com/yt-dlp/yt-dlp): video and sound from well over a thousand sites.
2. [gallery-dl](https://github.com/mikf/gallery-dl): pictures, galleries and posts (Instagram photos, Pinterest, Reddit, X, DeviantArt and more).
3. A plain download, for a link straight to a file.

A link that ends in a file name (`.pdf`, `.zip`, `.mp4`…) is fetched directly first.

**Sites that want you signed in.** Instagram, private videos and age or bot checks refuse a visitor who is not signed in. When a site says so, the download runs once more with the sign-in of your browser, read on this computer by yt-dlp or gallery-dl. Your browser's cookies are never read for a site that did not ask, and nothing is sent anywhere but to that site. Sign in to the site in your browser once, and choose the browser in the settings if it is not your default one.

## What you need

```sh
sudo pacman -S yt-dlp gallery-dl ffmpeg
```

`python3` (standard library only), `notify-send` for Spotlight's notifications, `wl-paste` for links from the clipboard. ffmpeg joins video and sound and makes the MP3s.

Keep yt-dlp up to date: sites change, and yt-dlp follows them within days.

## Install

In Pentad, open Settings → Widgets → From a link and paste this repository's link. Or clone it by hand:

```sh
git clone https://github.com/maxxxbond/pentad-downloader ~/.config/pentad/plugins/maxxxbond.downloader
```

Then open the left menu's tools and pick **Download**, or add it to the left menu in Settings → Widgets.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| Folder | your Downloads folder | Where files go. `~` works. |
| A folder for each site | off | `youtube.com/`, `instagram.com/` and so on inside that folder. |
| Video quality | up to 1080p | The highest picture to fetch. |
| Files that play everywhere | on | H.264 video in MP4, which phones, editors and messengers open. Off fetches the best codec the site has. |
| Whole playlists | off | A link to a video inside a playlist fetches only that video unless this is on. |
| Sign in with | your default browser | The browser whose sign-in is used when a site asks for one: Firefox, Zen, LibreWolf, Floorp, Chrome, Chromium, Brave, Vivaldi, Edge, Opera, or never. |

Spotlight downloads use the same settings: the widget writes them to `~/.config/pentad-downloader/settings.json`.

## The Pentad family

<p align="center">
<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/assets/family.png">
<img src="docs/assets/family-on-light.png" alt="The marks of the six pieces: Ring, Capture, Tools, Download, Greeter and Core" width="880">
</picture>
</p>

[Pentad](https://github.com/maxxxbond/pentad) is a desktop shell for Hyprland. These are the pieces of it that have a repository of their own. You take the one you need.

- [Ring](https://github.com/maxxxbond/pentad-ring): Your own actions in a round menu under the pointer.
- [Capture](https://github.com/maxxxbond/pentad-capture): A screenshot editor.
- [Tools](https://github.com/maxxxbond/pentad-tools): Small jobs on files, in a window or from a script.
- **Download**: Saves what a link points at. An extension for Pentad.
- [Greeter](https://github.com/maxxxbond/pentad-greeter): A login screen for greetd. Experimental.
- [Core](https://github.com/maxxxbond/pentad-core): The contracts the apps share. For developers.

The marks are cut like the Pentad mark: straight cuts, clear gaps, light from the upper left. The palest stone in each one stands for your work.

Technology should give us time back, not take it. That is the idea behind Pentad, and each piece is held to it: it does its one job and gets out of the way.

## Development

```sh
node --test tests/*.test.mjs                         # the queue
python3 -m unittest discover -s tests -p 'test_*.py' # helper fixtures and optional offscreen controller (PySide6)
```

- The queue shows the first progress sample at once, then updates about every 100 ms. Titles, files and completion appear at once.
- `helper/pentad_download.py` picks the program, reads its progress and prints JSON events, one per line: `engine`, `title`, `info` (who posted it and its caption, for other tools that call the helper), `progress`, `cookies`, `file`, `done` and `error`. It also prints the Spotlight items.
- `logic/jobs.mjs` keeps the queue and turns events into what a row shows.
- `Controller.qml` runs the helper for one link at a time; `View.qml` draws the tool.

Use it for things you are allowed to save. Some sites forbid downloading in their terms.

## License

GPL-3.0-only, like Pentad. The icons in `icons/` are Material Symbols by Google, Apache-2.0 (`LICENSES/material-symbols-Apache-2.0.txt`).
