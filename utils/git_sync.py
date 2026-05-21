"""
Git-синхронизация: pull, commit, push для Obsidian Vault.
"""
import subprocess
import logging

from config import get_vault_path

logger = logging.getLogger(__name__)


def run_git_command(command: list[str], cwd: str | None = None) -> tuple[bool, str]:
    """Выполняет git-команду в директории vault."""
    work_dir = cwd or get_vault_path()
    try:
        result = subprocess.run(
            ["git"] + command,
            cwd=work_dir,
            check=True,
            capture_output=True,
            text=True,
            timeout=30
        )
        logger.debug(f"Git {' '.join(command)}: OK")
        return True, result.stdout.strip()
    except subprocess.CalledProcessError as e:
        logger.error(f"Git {' '.join(command)} failed: {e.stderr}")
        return False, e.stderr
    except subprocess.TimeoutExpired:
        logger.error(f"Git {' '.join(command)} timeout")
        return False, "Timeout"


def git_pull() -> tuple[bool, str]:
    """Pull изменения из remote."""
    return run_git_command(["pull"])


def git_push(message: str = "Auto: Данные добавлены через Telegram") -> tuple[bool, str]:
    """Add + commit + push всех изменений."""
    ok, err = run_git_command(["add", "."])
    if not ok:
        return False, f"git add failed: {err}"

    ok, err = run_git_command(["commit", "-m", message])
    if not ok:
        # Нет изменений — не ошибка
        if "nothing to commit" in err.lower():
            logger.info("Git: нечего коммитить")
            return True, "nothing to commit"
        return False, f"git commit failed: {err}"

    ok, err = run_git_command(["push"])
    if not ok:
        return False, f"git push failed: {err}"

    return True, "pushed"
