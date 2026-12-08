"""Read the active driver through SFTP without changing controller files."""

from __future__ import annotations

import asyncio
import json
import logging
import zipfile
from importlib import import_module
from io import BytesIO
from pathlib import Path
from typing import Any

from .mapping import MAX_MAPPING_BYTES

SFTP_PORT = 52325
REMOTE_ARCHIVE = "/var/smart_dupline/actual_config/installation.zip"
REMOTE_DRIVER = "/var/smart_dupline/actual_config/installation_driver.xml"
REMOTE_FUNCTIONS = "/var/smart_dupline/actual_config/functions_configuration.xml"
DRIVER_NAME = "installation_driver.xml"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
FETCH_TIMEOUT = 45
LOGGER = logging.getLogger(__name__)
CONFIG_PATHS = (".", "/", "/var", "/var/smart_dupline", "/var/smart_dupline/actual_config")


class DriverFetchError(Exception):
    """The active driver could not be retrieved."""


class DriverAuthenticationError(DriverFetchError):
    """The controller rejected the SFTP login."""


class DriverFileNotFound(DriverFetchError):
    """The requested file is absent in this controller's layout."""


def load_local_credentials(path: str) -> dict[str, str] | None:
    """Load optional local test defaults without logging or bundling credentials."""
    file = Path(path)
    if not file.exists():
        return None
    if file.stat().st_size > 8192:
        raise ValueError("Local credentials file is too large")
    value = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not all(
        isinstance(value.get(key), str) and value[key] for key in ("username", "password")
    ):
        raise ValueError("Local credentials file needs username and password")
    return {key: value[key] for key in ("username", "password")}


def extract_driver_xml(archive: bytes) -> str:
    """Extract only the bounded driver member, without writing any files."""
    return _extract_configuration_xml(archive, DRIVER_NAME)


def _extract_configuration_xml(archive: bytes, filename: str) -> str:
    """Read exactly one bounded XML member in memory; never extract to disk."""
    if not archive or len(archive) > MAX_ARCHIVE_BYTES:
        raise DriverFetchError("Configuration archive is empty or too large")
    try:
        with zipfile.ZipFile(BytesIO(archive)) as project:
            matches = [
                item
                for item in project.infolist()
                if item.filename.replace("\\", "/").rsplit("/", 1)[-1] == filename
                and not item.is_dir()
            ]
            if len(matches) != 1:
                raise DriverFetchError(f"Expected one {filename} in the archive")
            item = matches[0]
            if item.flag_bits & 1 or item.file_size > MAX_MAPPING_BYTES:
                raise DriverFetchError("Driver XML is encrypted or too large")
            with project.open(item) as source:
                data = source.read(MAX_MAPPING_BYTES + 1)
            if len(data) > MAX_MAPPING_BYTES:
                raise DriverFetchError("Driver XML is too large")
            return data.decode("utf-8-sig")
    except (zipfile.BadZipFile, UnicodeError, RuntimeError, NotImplementedError, EOFError) as exc:
        raise DriverFetchError("Invalid controller configuration archive") from exc


async def async_probe_host_key(host: str, *, ssh: Any = None) -> Any:
    """Observe the SSH host key before the authenticated download."""
    if ssh is None:
        # AsyncSSH probes crypto libraries and reads optional package data on import.
        ssh = await asyncio.to_thread(import_module, "asyncssh")
    try:
        async with asyncio.timeout(15):
            key = await ssh.get_server_host_key(host, port=SFTP_PORT, config=None)
            if key is None:
                raise DriverFetchError("Controller did not provide an SSH host key")
            return key
    except (OSError, TimeoutError, ssh.Error) as exc:
        LOGGER.debug(
            "SFTP host-key probe failed for %s:%s: %s: %s",
            host,
            SFTP_PORT,
            type(exc).__name__,
            str(exc),
        )
        raise DriverFetchError("Unable to reach the controller's SFTP service") from exc


async def _async_read_file(
    host: str,
    username: str,
    password: str,
    host_key: Any,
    path: str,
    limit: int,
    *,
    ssh: Any = None,
) -> bytes:
    """Read one bounded configuration file, pinning the probed server key.

    First-use key observation is not independent identity verification. The subsequent
    authenticated connection must present that same key. No shell is ever opened.
    """
    if ssh is None:
        ssh = await asyncio.to_thread(import_module, "asyncssh")
    if host_key is None:
        raise DriverFetchError("An SSH host key is required")
    try:
        async with asyncio.timeout(FETCH_TIMEOUT):
            async with ssh.connect(
                host,
                port=SFTP_PORT,
                username=username,
                password=password,
                known_hosts=([host_key], [], [], [], [], [], []),
                config=None,
                client_keys=[],
                agent_path=None,
                connect_timeout=10,
                login_timeout=15,
            ) as connection:
                async with connection.start_sftp_client() as sftp:
                    async with sftp.open(path, "rb") as source:
                        chunks = []
                        total = 0
                        while True:
                            chunk = await source.read(min(65536, limit - total + 1))
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > limit:
                                raise DriverFetchError("Controller configuration file is too large")
                            chunks.append(chunk)
                        return b"".join(chunks)
    except ssh.PermissionDenied as exc:
        LOGGER.debug("SFTP authentication rejected by %s:%s", host, SFTP_PORT)
        raise DriverAuthenticationError("SFTP authentication failed") from exc
    except ssh.SFTPNoSuchFile as exc:
        raise DriverFileNotFound(f"Controller file not found: {path}") from exc
    except (OSError, TimeoutError, ssh.Error) as exc:
        detail = str(exc).replace(password, "<redacted>") if password else str(exc)
        LOGGER.debug(
            "SFTP file download failed for %s:%s: %s: %s",
            host,
            SFTP_PORT,
            type(exc).__name__,
            detail,
        )
        raise DriverFetchError("Unable to read the active controller configuration") from exc


async def async_fetch_archive(
    host: str,
    username: str,
    password: str,
    host_key: Any,
    *,
    ssh: Any = None,
) -> bytes:
    """Read the archive layout used by SxTool's controller-import helper."""
    return await _async_read_file(
        host, username, password, host_key, REMOTE_ARCHIVE, MAX_ARCHIVE_BYTES, ssh=ssh
    )


async def async_fetch_driver(
    host: str,
    username: str,
    password: str,
    host_key: Any,
    *,
    ssh: Any = None,
) -> str:
    """Prefer the live XML; try the ZIP layout only when that file is absent."""
    try:
        data = await _async_read_file(
            host, username, password, host_key, REMOTE_DRIVER, MAX_MAPPING_BYTES, ssh=ssh
        )
    except DriverFileNotFound:
        LOGGER.debug("Active driver XML absent; trying controller configuration archive")
        archive = await async_fetch_archive(host, username, password, host_key, ssh=ssh)
        return await asyncio.to_thread(extract_driver_xml, archive)
    if not data:
        raise DriverFetchError("Controller driver XML is empty")
    try:
        return data.decode("utf-8-sig")
    except UnicodeError as exc:
        raise DriverFetchError("Controller driver XML is not valid UTF-8") from exc


async def async_fetch_functions(host, username, password, host_key, *, ssh=None) -> str:
    """Fetch explicit configured connections with the same pinned SSH identity."""
    try:
        data = await _async_read_file(
            host,
            username,
            password,
            host_key,
            REMOTE_FUNCTIONS,
            MAX_MAPPING_BYTES,
            ssh=ssh,
        )
    except DriverFileNotFound:
        archive = await async_fetch_archive(host, username, password, host_key, ssh=ssh)
        return await asyncio.to_thread(
            _extract_configuration_xml,
            archive,
            "functions_configuration.xml",
        )
    if not data:
        raise DriverFetchError("Controller functions configuration is empty")
    try:
        return data.decode("utf-8-sig")
    except UnicodeError as exc:
        raise DriverFetchError("Controller functions configuration is not valid UTF-8") from exc


async def async_list_controller_files(
    host: str,
    username: str,
    password: str,
    host_key: Any,
    *,
    paths: tuple[str, ...] = CONFIG_PATHS,
    ssh: Any = None,
) -> list[tuple[str, list[str]]]:
    """List requested directories through SFTP, never opening file contents or a shell."""
    if ssh is None:
        ssh = await asyncio.to_thread(import_module, "asyncssh")
    if host_key is None:
        raise DriverFetchError("An SSH host key is required")
    listings = []
    try:
        async with asyncio.timeout(FETCH_TIMEOUT):
            async with ssh.connect(
                host,
                port=SFTP_PORT,
                username=username,
                password=password,
                known_hosts=([host_key], [], [], [], [], [], []),
                config=None,
                client_keys=[],
                agent_path=None,
                connect_timeout=10,
                login_timeout=15,
            ) as connection:
                async with connection.start_sftp_client() as sftp:
                    try:
                        cwd = await sftp.realpath(".")
                        listings.append(("SFTP starting directory", [str(cwd)]))
                    except (OSError, ssh.Error) as exc:
                        listings.append(("SFTP starting directory", [type(exc).__name__]))
                    for path in paths:
                        names = []
                        try:
                            async for entry in sftp.scandir(path):
                                name = str(entry.filename)
                                if name in (".", ".."):
                                    continue
                                # SFTP v3 attrs may only provide POSIX permission bits.
                                mode = entry.attrs.permissions or 0
                                suffix = "/" if mode & 0o170000 == 0o040000 else ""
                                names.append(name + suffix)
                                if len(names) >= 100:
                                    names.append("[listing limited to 100 entries]")
                                    break
                        except (OSError, ssh.Error) as exc:
                            names.append(f"[{type(exc).__name__}]")
                        listings.append((path, names))
        return listings
    except ssh.PermissionDenied as exc:
        raise DriverAuthenticationError("SFTP authentication failed") from exc
    except (OSError, TimeoutError, ssh.Error) as exc:
        raise DriverFetchError("Unable to list controller configuration directories") from exc
