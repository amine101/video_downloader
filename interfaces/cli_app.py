import argparse
import os
import sys

from core.downloader import VideoDownloader
from core.metadata_manager import MetadataManager
from core.config import load_config


def build_parser():
    parser = argparse.ArgumentParser(
        description="VideoDownloader is a wrapper CLI around yt-dlp with per-user metadata."
    )
    parser.add_argument(
        "--download-dir",
        default=None,
        help="Base directory where videos and metadata will be stored. "
             "If omitted, uses the download_root from config.yaml.",
    )
    parser.add_argument(
        "--url",
        required=False,
        help="User/channel/playlist URL (TikTok, YouTube, etc.).",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser(
        "refresh",
        help="Fetch user videos, download missing ones, update metadata.",
    )

    subparsers.add_parser(
        "list",
        help="List known videos for the given source.",
    )

    delete_p = subparsers.add_parser(
        "delete",
        help="Delete a downloaded video file and mark it as deleted_local.",
    )
    delete_p.add_argument("--video-id", required=True)

    ignore_p = subparsers.add_parser(
        "ignore",
        help="Mark a video as ignored (no download on refresh).",
    )
    ignore_p.add_argument("--video-id", required=True)
    ignore_p.add_argument(
        "--no-ignore",
        action="store_true",
        help="Unset ignore flag instead of setting it.",
    )

    return parser


def run_cli(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.url and args.command in ("refresh", "list", "delete", "ignore"):
        parser.error("--url is required for this command")

    cfg = load_config()
    default_root = cfg.get("paths", {}).get("download_root")
    download_root = os.path.abspath(args.download_dir or default_root)

    downloader = VideoDownloader(download_root)
    meta_mgr = MetadataManager(download_root)
    source_url = args.url

    if args.command == "refresh":
        spinner_chars = cfg.get("cli", {}).get(
            "spinner_chars",
            ["|", "/", "-", "\\"],
        )
        if not spinner_chars:
            spinner_chars = ["|", "/", "-", "\\"]

        idx = 0

        def progress_cb(stage, current, total, message):
            nonlocal idx
            ch = spinner_chars[idx % len(spinner_chars)]
            idx += 1
            if total:
                text = f"{ch} {message} [{current}/{total}]"
            else:
                text = f"{ch} {message}"
            sys.stdout.write("\r" + text)
            sys.stdout.flush()

        def log_cb(msg):
            sys.stdout.write("\n[INFO] " + msg + "\n")
            sys.stdout.flush()

        downloaded, total = downloader.refresh_user(
            source_url,
            progress_cb=progress_cb,
            log_cb=log_cb,
        )

        sys.stdout.write("\n")
        sys.stdout.flush()

        print("Refreshed source:", source_url)
        print("Newly downloaded videos:", downloaded)
        print("Total known videos:", total)

    elif args.command == "list":
        profile_name, meta = meta_mgr.find_profile_by_url(source_url)
        if not profile_name or not meta:
            print("No profile found for this URL yet.")
            return
        items = meta_mgr.list_videos(profile_name)
        profile_id = meta.get("profile_id") or profile_name
        print("Profile:", profile_id)
        print("Platform:", meta.get("platform", "unknown"))
        print("Videos:")
        for vid, info in items:
            flags = []
            if info.get("ignored"):
                flags.append("IGNORED")
            if info.get("deleted_remote"):
                flags.append("DELETED_REMOTE")
            if info.get("deleted_local"):
                flags.append("DELETED_LOCAL")
            flags_str = (" [" + ", ".join(flags) + "]") if flags else ""
            print("- {id}: {title}{flags}".format(
                id=vid,
                title=info.get("title") or "",
                flags=flags_str,
            ))

    elif args.command == "delete":
        ok = downloader.delete_video_file(source_url, args.video_id)
        if ok:
            print("Deleted video file for:", args.video_id)
        else:
            print("Failed to delete video file or video not found.")

    elif args.command == "ignore":
        ignored = not args.no_ignore
        ok = downloader.set_ignore_video(source_url, args.video_id, ignored)
        if ok:
            print("Video", args.video_id, "ignored =", ignored)
        else:
            print("Video not found:", args.video_id)
