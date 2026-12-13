import os
from datetime import datetime
from pathlib import Path
from utils.PageUtils import process_username


def resolve_game_video(video, assets):
    """Resolve a moved project's downloads while preserving custom paths and missing inputs."""
    if not video:
        return video
    recorded = Path(video)
    downloads = Path("videos/downloads")
    if recorded.is_absolute() and recorded.parent.parts[-2:] == downloads.parts and not recorded.is_file():
        relocated = Path(assets) / downloads / recorded.name
        if relocated.is_file():
            return str(relocated.resolve())
    return video


def get_user_base_dir(username):
    """
    Get base directory for user data, use same base dir for all game_type
    Use safe username to avoid windows issues with special characters
    """
    raw_username, safe_username = process_username(username)
    return os.path.join("b50_datas", safe_username)

def get_user_media_dir(username, game_type="maimai", archive_id=None):
    """Get media directory for user data. When archive_id is provided, images are stored in an archive-specific subdirectory."""
    base_dir = get_user_base_dir(username)
    if archive_id is not None:
        image_dir = os.path.join(base_dir, "images", str(archive_id))
    else:
        image_dir = os.path.join(base_dir, "images")
    return {
        'image_dir': image_dir,
        'output_video_dir': os.path.join(base_dir, "videos"),
    }
