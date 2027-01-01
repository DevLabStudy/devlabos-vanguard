import hashlib
import importlib.machinery
import importlib.util
import os
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "config/includes.chroot/usr/local/bin/devlabos-update"
loader = importlib.machinery.SourceFileLoader("devlabos_update", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
updater = importlib.util.module_from_spec(spec)
loader.exec_module(updater)


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.release_file = Path(self.tmp.name) / "devlabos-release"
        self.release_file.write_text('NAME="DevLabOS"\nVERSION="1.0"\n', encoding="utf-8")
        self.local = {"VERSION": "1.0"}
        self.data = b"example patch"
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.manifest = {
            "latest_version": "1.1",
            "releases": [{
                "version": "1.1",
                "patch_deb_url": "https://example.org/patch.deb",
                "patch_sha256": self.digest,
            }],
        }

    def test_equivalent_versions_do_not_trigger_update(self):
        self.assertEqual(updater.parse_version("1.0"), updater.parse_version("1.0.0"))
        with patch.object(updater, "run_privileged_script", return_value=0) as run, \
             patch.object(updater, "download_file") as download, \
             patch.object(updater.shutil, "which", return_value=None):
            updater.perform_update({"latest_version": "1.0.0", "releases": [{"version": "1.0.0"}]}, self.local)
        download.assert_not_called()
        self.assertNotIn("sed -i", run.call_args.args[0])

    def test_rejects_missing_patch_or_checksum_before_privileged_operations(self):
        cases = [
            {"latest_version": "1.1", "releases": []},
            {"latest_version": "1.1", "latest_ota_version": "1.1", "releases": [{"version": "1.1", "patch_deb_url": "https://example.org/a.deb"}]},
            {"latest_version": "1.1;invalid", "releases": []},
        ]
        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "run_privileged_script") as run, \
             patch.object(updater, "download_file") as download:
            for manifest in cases:
                with self.subTest(manifest=manifest), self.assertRaises((ValueError, RuntimeError)):
                    updater.perform_update(manifest, self.local)
        run.assert_not_called()
        download.assert_not_called()
        self.assertIn('VERSION="1.0"', self.release_file.read_text())

    def test_mismatch_prevents_installation(self):
        def download(_url, path):
            Path(path).write_bytes(b"unexpected data")

        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "download_file", side_effect=download), \
             patch.object(updater, "run_privileged_script") as run:
            with self.assertRaisesRegex(RuntimeError, "SHA256"):
                updater.perform_update(self.manifest, self.local)
        run.assert_not_called()
        self.assertIn('VERSION="1.0"', self.release_file.read_text())

    def test_valid_patch_is_installed_before_version_change_and_cleaned(self):
        paths = []

        def download(_url, path):
            paths.append(Path(path))
            paths[-1].write_bytes(self.data)

        def run(script, **_kwargs):
            self.assertTrue(paths[0].exists())
            self.assertIn("apt-get install -y", script)
            self.assertLess(script.index("apt-get install -y"), script.index("sed -i"))
            self.assertNotIn("|| true", script)
            return 0

        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "download_file", side_effect=download), \
             patch.object(updater, "run_privileged_script", side_effect=run):
            updater.perform_update(self.manifest, self.local)
        self.assertFalse(paths[0].exists())

    def test_failing_privileged_operation_is_reported(self):
        def download(_url, path):
            Path(path).write_bytes(self.data)

        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "download_file", side_effect=download), \
             patch.object(updater, "run_privileged_script", return_value=1):
            with self.assertRaisesRegex(RuntimeError, "kodem błędu 1"):
                updater.perform_update(self.manifest, self.local)
        self.assertIn('VERSION="1.0"', self.release_file.read_text())

    def test_checksum_is_mandatory(self):
        path = Path(self.tmp.name) / "patch.deb"
        path.write_bytes(self.data)
        for invalid in ("", "not-a-checksum"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                updater.verify_sha256(path, invalid)
        self.assertTrue(updater.verify_sha256(path, self.digest))

    def test_manifest_validation_and_network_failure(self):
        invalid = [None, {}, {"latest_version": "v1.1", "releases": []},
                   {"latest_version": "1.1", "releases": []},
                   {"latest_version": "1.1", "releases": [{"version": "1.1", "patch_deb_url": "https://example.org/a.deb"}]}]
        for manifest in invalid:
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                updater.validate_manifest(manifest)
        with patch.object(updater, "fetch_json", side_effect=urllib.error.URLError("offline")) as fetch:
            with self.assertRaisesRegex(RuntimeError, "manifestu OTA"):
                updater.fetch_manifest()
            self.assertEqual(fetch.call_count, 1)

    def test_manifest_without_patch_is_not_announced_as_available(self):
        data = {"latest_version": "1.1", "releases": [{"version": "1.1", "patch_deb_url": "", "patch_sha256": ""}]}
        with patch.object(updater, "fetch_manifest", return_value=(data, "manifest")), \
             patch.object(updater, "read_local_release", return_value={"NAME": "DevLabOS", "VERSION": "1.0", "CODENAME": "Vanguard"}), \
             patch("builtins.print") as print_output:
            self.assertEqual(updater.cmd_check(), 0)
        output = " ".join(str(call) for call in print_output.call_args_list)
        self.assertIn("Brak łatki OTA", output)

    def test_missing_ota_patch_still_runs_standard_package_updates(self):
        manifest = {
            "latest_version": "1.1",
            "latest_ota_version": "1.1",
            "releases": [{"version": "1.1", "patch_deb_url": "", "patch_sha256": ""}],
        }
        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "run_privileged_script", return_value=0) as run, \
             patch.object(updater, "download_file") as download, \
             patch.object(updater.shutil, "which", return_value=None):
            updater.perform_update(manifest, self.local)
        download.assert_not_called()
        script = run.call_args.args[0]
        self.assertIn("apt-get update", script)
        self.assertIn("apt-get upgrade", script)
        self.assertIn("Brak nowej łatki OTA", script)
        self.assertNotIn("apt-get install -y \"$ROOT_STAGE/patch.deb\"", script)
        self.assertIn('VERSION="1.0"', self.release_file.read_text())

    def test_download_failure_stops_before_privileged_operations(self):
        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "download_file", side_effect=urllib.error.URLError("offline")), \
             patch.object(updater, "run_privileged_script") as run:
            with self.assertRaises(urllib.error.URLError):
                updater.perform_update(self.manifest, self.local)
        run.assert_not_called()
        self.assertIn('VERSION="1.0"', self.release_file.read_text())

    def test_version_changes_only_after_successful_install(self):
        apt = Path(self.tmp.name) / "apt-get"
        apt.write_text('#!/bin/sh\n[ "$1" != install ] || [ "$FAIL_INSTALL" = 0 ]\n', encoding="utf-8")
        apt.chmod(0o755)
        env = {**os.environ, "PATH": f"{self.tmp.name}:/usr/bin:/bin", "FAIL_INSTALL": "1"}

        def download(_url, path):
            Path(path).write_bytes(self.data)

        def run(script, **_kwargs):
            return subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env, check=False).returncode

        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "download_file", side_effect=download), \
             patch.object(updater, "run_privileged_script", side_effect=run), \
             patch.object(updater.shutil, "which", return_value=None):
            with self.assertRaises(RuntimeError):
                updater.perform_update(self.manifest, self.local)
            self.assertIn('VERSION="1.0"', self.release_file.read_text())
            env["FAIL_INSTALL"] = "0"
            updater.perform_update(self.manifest, self.local)
        self.assertIn('VERSION="1.1"', self.release_file.read_text())

    def test_truncated_download_is_rejected(self):
        import http.server, socketserver, threading

        class TruncatedHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "1024")
                self.end_headers()
                self.wfile.write(b"partial")

        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), TruncatedHandler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            dest = Path(self.tmp.name) / "trunc.deb"
            with self.assertRaisesRegex(RuntimeError, "przerwane"):
                updater.download_file(f"http://127.0.0.1:{port}/patch.deb", dest)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_download_rejects_declared_patch_over_size_limit(self):
        import http.server, socketserver, threading

        class OversizedHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(updater.MAX_PATCH_BYTES + 1))
                self.end_headers()

        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), OversizedHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            port = srv.server_address[1]
            dest = Path(self.tmp.name) / "oversized.deb"
            with self.assertRaisesRegex(RuntimeError, "przekracza limit"):
                updater.download_file(f"http://127.0.0.1:{port}/patch.deb", dest)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_https_to_http_redirect_downgrade_is_blocked(self):
        import urllib.request

        handler = updater._NoHttpsDowngradeRedirectHandler()
        req = urllib.request.Request("https://example.org/patch.deb")
        with self.assertRaisesRegex(urllib.error.URLError, "HTTPS"):
            handler.redirect_request(req, None, 302, "Found", {}, "http://example.org/patch.deb")

    def test_gui_does_not_silently_fall_back_to_sudo_without_pkexec(self):
        with patch.object(updater.os, "geteuid", return_value=1000), \
             patch.object(updater.shutil, "which", return_value=None), \
             patch.object(updater.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(RuntimeError, "pkexec"):
                updater.run_privileged_script("true\n", use_pkexec=True)
        popen.assert_not_called()

    def test_dinstall_update_failure_does_not_block_os_patch(self):
        apt = Path(self.tmp.name) / "apt-get"
        apt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        apt.chmod(0o755)
        dinstall = Path(self.tmp.name) / "dinstall"
        dinstall.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        dinstall.chmod(0o755)
        env = {**os.environ, "PATH": f"{self.tmp.name}:/usr/bin:/bin"}
        observed_modes = []

        def download(_url, path):
            Path(path).write_bytes(self.data)

        def run(script, **_kwargs):
            import stat
            # Confirm temp_dir is 0755 and deb is 0644 when run_privileged_script is invoked
            for token in script.split():
                if token.endswith(".deb") and os.path.exists(token):
                    observed_modes.append(stat.S_IMODE(os.stat(os.path.dirname(token)).st_mode))
                    observed_modes.append(stat.S_IMODE(os.stat(token).st_mode))
            return subprocess.run(["bash", "-euo", "pipefail", "-c", script], env=env, check=False).returncode

        with patch.object(updater, "RELEASE_FILE", str(self.release_file)), \
             patch.object(updater, "download_file", side_effect=download), \
             patch.object(updater, "run_privileged_script", side_effect=run), \
             patch.object(updater.shutil, "which", side_effect=lambda name, path=None: str(dinstall) if name == "dinstall" else None):
            updater.perform_update(self.manifest, self.local)
        self.assertIn('VERSION="1.1"', self.release_file.read_text())
        self.assertEqual(observed_modes, [0o700, 0o644])

    def test_fetch_json_blocks_https_downgrade_and_oversized_response(self):
        import io
        import urllib.request

        class FakeResponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        handler = updater._NoHttpsDowngradeRedirectHandler()
        req = urllib.request.Request("https://example.org/manifest.json")
        with self.assertRaisesRegex(urllib.error.URLError, "HTTPS"):
            handler.redirect_request(req, None, 302, "Found", {}, "http://example.org/manifest.json")

        with patch.object(updater, "_open_url", side_effect=urllib.error.URLError("HTTPS")):
            with self.assertRaisesRegex(urllib.error.URLError, "HTTPS"):
                updater.fetch_json("https://example.org/manifest.json")

        oversized = b"x" * (updater.MAX_MANIFEST_BYTES + 10)
        with patch.object(updater, "_open_url", return_value=FakeResponse(oversized)):
            with self.assertRaisesRegex(ValueError, "rozmiar"):
                updater.fetch_json("https://example.org/manifest.json")

    def test_is_live_session_blocks_notify_and_perform_update(self):
        live_dir = Path(self.tmp.name) / "live-medium"
        live_dir.mkdir()
        cmdline = Path(self.tmp.name) / "cmdline"
        cmdline.write_text("BOOT_IMAGE=/live/vmlinuz boot=live components\n", encoding="utf-8")

        orig_exists = updater.os.path.exists
        with patch.object(
            updater.os.path,
            "exists",
            side_effect=lambda p: True if p == "/run/live/medium" else orig_exists(p),
        ):
            self.assertTrue(updater.is_live_session())

        with patch.object(updater.os.path, "exists", return_value=False), \
             patch("builtins.open", return_value=cmdline.open("r", encoding="utf-8")):
            self.assertTrue(updater.is_live_session())

        with patch.object(updater, "is_live_session", return_value=True), \
             patch.object(updater, "fetch_manifest") as fetch_m, \
             patch.object(updater, "run_privileged_script") as run:
            self.assertEqual(updater.cmd_notify(), 0)
            fetch_m.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "Live"):
                updater.perform_update(self.manifest, self.local)
            run.assert_not_called()

    def test_read_local_release_requires_version_file(self):
        with patch.object(updater, "RELEASE_FILE", str(self.release_file)):
            info = updater.read_local_release()
        self.assertEqual(info["VERSION"], "1.0")

        missing = Path(self.tmp.name) / "missing-release"
        with patch.object(updater, "RELEASE_FILE", str(missing)):
            with self.assertRaisesRegex(RuntimeError, "Brak pliku wersji"):
                updater.read_local_release()


if __name__ == "__main__":
    unittest.main()
