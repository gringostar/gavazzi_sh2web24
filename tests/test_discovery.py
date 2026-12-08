"""Read-only SFTP contract and bounded archive handling."""

import json
import threading
import zipfile
from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace

import pytest
from conftest import discovery, mapping


def archive(entries):
    data = BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as project:
        for name, value in entries:
            project.writestr(name, value)
    return data.getvalue()


@pytest.mark.parametrize(
    "name",
    [
        "installation_driver.xml",
        "CGC_01/installation_driver.xml",
        "\\CGC_01/installation_driver.xml",
    ],
)
def test_extract_driver_in_memory(name):
    data = archive([(name, "<sxweb/>"), ("other.xml", "not the driver")])
    assert discovery.extract_driver_xml(data) == "<sxweb/>"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not a zip",
        archive([]),
        archive([("another.xml", "<sxweb/>")]),
        archive([("a/installation_driver.xml", "A"), ("b/installation_driver.xml", "B")]),
        archive([("installation_driver.xml", b"\xff")]),
        archive([("installation_driver.xml", "a" * (mapping.MAX_MAPPING_BYTES + 1))]),
    ],
)
def test_invalid_or_ambiguous_archive_rejected(data):
    with pytest.raises(discovery.DriverFetchError):
        discovery.extract_driver_xml(data)


def test_synthetic_archive_preserves_discovered_controls(synthetic_driver):
    data = archive([("CGC_01/installation_driver.xml", synthetic_driver)])
    text = discovery.extract_driver_xml(data)
    assert text == synthetic_driver
    assert mapping.parse_mapping(text) == mapping.parse_mapping(synthetic_driver)
    assert len(mapping.parse_mapping(text)) == 3


def test_local_defaults_optional_and_validated(tmp_path):
    path = tmp_path / "sftp.json"
    assert discovery.load_local_credentials(str(path)) is None
    path.write_text(json.dumps({"username": "test", "password": "not-real", "ignored": 1}))
    assert discovery.load_local_credentials(str(path)) == {
        "username": "test",
        "password": "not-real",
    }
    path.write_text("{}")
    with pytest.raises(ValueError):
        discovery.load_local_credentials(str(path))


class SSHError(Exception):
    pass


class PermissionDenied(SSHError):
    pass


class NoSuchFile(SSHError):
    pass


class FakeSSH:
    Error = SSHError
    PermissionDenied = PermissionDenied
    SFTPNoSuchFile = NoSuchFile

    def __init__(self, data=b"configuration archive"):
        self.data = data
        self.calls = []
        self.host_key = object()
        self.closed = False
        self.fail_auth = False
        self.fail_key = False

    async def get_server_host_key(self, host, *, port, config):
        self.calls.append(("probe", host, {"port": port, "config": config}))
        return self.host_key

    @asynccontextmanager
    async def connect(self, host, **kwargs):
        self.calls.append(("connect", host, kwargs))
        if self.fail_auth:
            raise PermissionDenied
        if self.fail_key:
            raise SSHError("Host key mismatch")
        assert kwargs["known_hosts"] == ([self.host_key], [], [], [], [], [], [])
        try:
            yield SimpleNamespace(start_sftp_client=self.sftp)
        finally:
            self.closed = True

    @asynccontextmanager
    async def sftp(self):
        yield SimpleNamespace(open=self.open)

    @asynccontextmanager
    async def open(self, path, mode):
        self.calls.append(("open", path, mode))
        assert path == discovery.REMOTE_ARCHIVE
        assert mode == "rb"
        source = BytesIO(self.data)

        async def read(size):
            return source.read(size)

        yield SimpleNamespace(read=read)


async def test_fetch_pins_key_and_only_reads_known_archive():
    ssh = FakeSSH()
    key = await discovery.async_probe_host_key("controller", ssh=ssh)
    data = await discovery.async_fetch_archive("controller", "test", "not-real", key, ssh=ssh)
    assert data == ssh.data
    assert ssh.closed
    assert [call[0] for call in ssh.calls] == ["probe", "connect", "open"]
    options = ssh.calls[1][2]
    assert options["port"] == 52325
    assert options["client_keys"] == [] and options["agent_path"] is None


async def test_bad_credentials_classified_without_disclosing_them():
    ssh = FakeSSH()
    ssh.fail_auth = True
    with pytest.raises(discovery.DriverAuthenticationError) as raised:
        await discovery.async_fetch_archive("controller", "test", "not-real", ssh.host_key, ssh=ssh)
    assert "not-real" not in str(raised.value)
    assert not any(call[0] == "open" for call in ssh.calls)


async def test_changed_key_cannot_download():
    ssh = FakeSSH()
    ssh.fail_key = True
    with pytest.raises(discovery.DriverFetchError):
        await discovery.async_fetch_archive("controller", "test", "not-real", ssh.host_key, ssh=ssh)
    assert not any(call[0] == "open" for call in ssh.calls)


async def test_bounded_download_closes_session(monkeypatch):
    monkeypatch.setattr(discovery, "MAX_ARCHIVE_BYTES", 10)
    ssh = FakeSSH(b"x" * 11)
    with pytest.raises(discovery.DriverFetchError):
        await discovery.async_fetch_archive("controller", "test", "not-real", ssh.host_key, ssh=ssh)
    assert ssh.closed


async def test_no_host_key_cannot_download():
    ssh = FakeSSH()
    with pytest.raises(discovery.DriverFetchError):
        await discovery.async_fetch_archive("controller", "test", "not-real", None, ssh=ssh)
    assert ssh.calls == []


async def test_dependency_import_runs_outside_event_loop(monkeypatch):
    loop_thread = threading.get_ident()
    imports = []
    ssh = FakeSSH()

    def import_ssh(name):
        assert threading.get_ident() != loop_thread
        imports.append(name)
        return ssh

    monkeypatch.setattr(discovery, "import_module", import_ssh)
    key = await discovery.async_probe_host_key("controller")
    assert await discovery.async_fetch_archive("controller", "test", "not-real", key) == ssh.data
    assert imports == ["asyncssh", "asyncssh"]


async def test_failure_logs_redact_password(monkeypatch, caplog):
    ssh = FakeSSH()

    @asynccontextmanager
    async def bad_connect(*args, **kwargs):
        raise SSHError("server error echoes not-real")
        yield  # pragma: no cover

    monkeypatch.setattr(ssh, "connect", bad_connect)
    with caplog.at_level("DEBUG"), pytest.raises(discovery.DriverFetchError):
        await discovery.async_fetch_archive("controller", "test", "not-real", ssh.host_key, ssh=ssh)
    assert "SSHError" in caplog.text
    assert "<redacted>" in caplog.text
    assert "not-real" not in caplog.text


async def test_file_listing_uses_only_directory_operations():
    class DirectorySSH(FakeSSH):
        @asynccontextmanager
        async def sftp(self):
            async def realpath(path):
                self.calls.append(("realpath", path))
                return "/home/test"

            async def scandir(path):
                self.calls.append(("scandir", path))
                if path == "/missing":
                    raise SSHError("No such file")
                for name, mode in [
                    (".", 0o040755),
                    ("actual_config", 0o040755),
                    ("installation.zip", 0o100644),
                ]:
                    yield SimpleNamespace(filename=name, attrs=SimpleNamespace(permissions=mode))

            yield SimpleNamespace(realpath=realpath, scandir=scandir)

    ssh = DirectorySSH()
    result = await discovery.async_list_controller_files(
        "controller",
        "test",
        "not-real",
        ssh.host_key,
        paths=("/config", "/missing"),
        ssh=ssh,
    )
    assert result == [
        ("SFTP starting directory", ["/home/test"]),
        ("/config", ["actual_config/", "installation.zip"]),
        ("/missing", ["[SSHError]"]),
    ]
    assert not any(call[0] == "open" for call in ssh.calls)
    assert ssh.closed


class LayoutSSH(FakeSSH):
    def __init__(self, files):
        super().__init__()
        self.files = files

    @asynccontextmanager
    async def open(self, path, mode):
        assert mode == "rb"
        self.calls.append(("open", path, mode))
        if path not in self.files:
            raise NoSuchFile
        value = self.files[path]
        if isinstance(value, Exception):
            raise value
        source = BytesIO(value)

        async def read(size):
            return source.read(size)

        yield SimpleNamespace(read=read)


async def test_live_xml_layout_does_not_request_archive():
    ssh = LayoutSSH({discovery.REMOTE_DRIVER: b"<sxweb/>"})
    assert (
        await discovery.async_fetch_driver(
            "controller",
            "test",
            "not-real",
            ssh.host_key,
            ssh=ssh,
        )
        == "<sxweb/>"
    )
    assert [call[1] for call in ssh.calls if call[0] == "open"] == [discovery.REMOTE_DRIVER]
    assert ssh.closed


async def test_archive_layout_fallback_on_missing_xml():
    data = archive([("CGC_01/installation_driver.xml", "<sxweb/>")])
    ssh = LayoutSSH({discovery.REMOTE_ARCHIVE: data})
    assert (
        await discovery.async_fetch_driver(
            "controller",
            "test",
            "not-real",
            ssh.host_key,
            ssh=ssh,
        )
        == "<sxweb/>"
    )
    assert [call[1] for call in ssh.calls if call[0] == "open"] == [
        discovery.REMOTE_DRIVER,
        discovery.REMOTE_ARCHIVE,
    ]


async def test_xml_permission_error_does_not_trigger_fallback():
    ssh = LayoutSSH({discovery.REMOTE_DRIVER: SSHError("Access denied")})
    with pytest.raises(discovery.DriverFetchError):
        await discovery.async_fetch_driver("controller", "test", "not-real", ssh.host_key, ssh=ssh)
    assert [call[1] for call in ssh.calls if call[0] == "open"] == [discovery.REMOTE_DRIVER]


@pytest.mark.parametrize("data", [b"", b"\xff", b"a" * (mapping.MAX_MAPPING_BYTES + 1)])
async def test_invalid_or_oversized_live_xml_is_rejected(data):
    ssh = LayoutSSH({discovery.REMOTE_DRIVER: data})
    with pytest.raises(discovery.DriverFetchError):
        await discovery.async_fetch_driver("controller", "test", "not-real", ssh.host_key, ssh=ssh)
    assert [call[1] for call in ssh.calls if call[0] == "open"] == [discovery.REMOTE_DRIVER]


async def test_functions_fetch_reads_only_pinned_configuration_file():
    ssh = LayoutSSH({discovery.REMOTE_FUNCTIONS: b"<configuration/>"})
    text = await discovery.async_fetch_functions(
        "controller",
        "test",
        "not-real",
        ssh.host_key,
        ssh=ssh,
    )
    assert text == "<configuration/>"
    assert [call[1:] for call in ssh.calls if call[0] == "open"] == [
        (discovery.REMOTE_FUNCTIONS, "rb"),
    ]
    assert ssh.closed


async def test_functions_archive_fallback_selects_only_correct_member():
    data = archive(
        [
            ("CGC_01/installation_driver.xml", "<sxweb/>"),
            ("CGC_01/functions_configuration.xml", "<configuration/>"),
        ]
    )
    ssh = LayoutSSH({discovery.REMOTE_ARCHIVE: data})
    assert (
        await discovery.async_fetch_functions(
            "controller",
            "test",
            "not-real",
            ssh.host_key,
            ssh=ssh,
        )
        == "<configuration/>"
    )


@pytest.mark.parametrize("data", [b"", b"\xff", b"a" * (mapping.MAX_MAPPING_BYTES + 1)])
async def test_functions_fetch_rejects_empty_invalid_or_oversized_text(data):
    ssh = LayoutSSH({discovery.REMOTE_FUNCTIONS: data})
    with pytest.raises(discovery.DriverFetchError):
        await discovery.async_fetch_functions(
            "controller",
            "test",
            "not-real",
            ssh.host_key,
            ssh=ssh,
        )
