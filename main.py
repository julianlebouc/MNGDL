"""Entry point for MNGDL — Manga Volume Downloader."""

from mngdl.gui import MangaDownloaderApp


def main() -> None:
    app = MangaDownloaderApp()
    app.mainloop()


if __name__ == "__main__":
    main()
