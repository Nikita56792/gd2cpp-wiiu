#!/usr/bin/env python3
"""Host tests for tools/wiiu_port/openbr_net.py (protocol, UDP/HTTP dashboard, live cmd, FTP atomic upload + rollback)."""
import ftplib
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import openbr_net as net


class FakeFTP:
    """In-memory FTP mock exercising storbinary, retrbinary, size, rename, delete, mkd, cwd, and failure injection."""

    def __init__(self, fail_second_rename=False, corrupt_on_readback=False):
        self.files = {}
        self.dirs = {"/"}
        self._pwd = "/"
        self.fail_second_rename = fail_second_rename
        self.corrupt_on_readback = corrupt_on_readback
        self.rename_calls = 0

    def pwd(self):
        return self._pwd

    def cwd(self, path):
        if path not in self.dirs:
            raise ftplib.error_perm("550 No such directory")
        self._pwd = path

    def mkd(self, path):
        if path in self.dirs:
            raise ftplib.error_perm("550 File exists")
        self.dirs.add(path)

    def storbinary(self, cmd, stream, blocksize=8192):
        assert cmd.startswith("STOR ")
        path = cmd[5:]
        self.files[path] = stream.read()

    def retrbinary(self, cmd, callback, blocksize=8192):
        assert cmd.startswith("RETR ")
        path = cmd[5:]
        if path not in self.files:
            raise ftplib.error_perm("550 Not found")
        data = self.files[path]
        if self.corrupt_on_readback:
            data = b"corrupted!" + data[10:]
        callback(data)

    def size(self, path):
        if path not in self.files:
            raise ftplib.error_perm("550 Not found")
        return len(self.files[path])

    def delete(self, path):
        if path not in self.files:
            raise ftplib.error_perm("550 Not found")
        del self.files[path]

    def rename(self, src, dst):
        self.rename_calls += 1
        if self.fail_second_rename and self.rename_calls == 2:
            raise ftplib.error_temp("451 Simulated rename failure")
        if src not in self.files:
            raise ftplib.error_perm("550 Not found")
        self.files[dst] = self.files.pop(src)


class OpenBRNetTests(unittest.TestCase):
    def test_protocol_and_capture_gaps(self):
        self.assertIsNone(net.parse_packet(b"BAD 1 2 3"))
        pkt1 = net.parse_packet(b"OBR1 1234abcd 1 100 heartbeat frame=10 stage=tv_3d detail=draw stalled_ms=0 gpu_pending=1 swaps=5 flips=5 dropped=0")
        pkt2 = net.parse_packet(b"OBR1 1234abcd 4 350 log [Telemetry] frame=25 scene=mp_main.layout frame_ms=16.667 peak_ms=18.2 update_ms=4.1 wait_ms=5.0 render_ms=7.0 present_ms=0.5 collect_ms=2.0 draw_ms=1.0 drc_ms=3.5 draws=320 ui=12 pmc_mode=1 ipc=0.85 pmc3=12345 dropped=0")
        pkt3 = net.parse_packet(b"OBR1 1234abcd 5 500 log [MEM2] live heapFree=412.50 MB largest=280.00 MB mem1Free=14.25 MB fgFree=32.00 MB")
        cap = net.Capture()
        cap.accept(pkt1, "192.168.43.10")
        cap.accept(pkt2, "192.168.43.10")
        cap.accept(pkt3, "192.168.43.10")
        snap = cap.snapshot()
        self.assertEqual(snap["gaps"], 2)  # seq 2 and 3 missed
        self.assertEqual(snap["heartbeat"]["detail"], "draw")
        self.assertEqual(snap["heartbeat"]["gpu_pending"], 1)
        self.assertAlmostEqual(snap["samples"][0]["fps"], 60.0, delta=0.1)
        self.assertEqual(snap["samples"][0]["pmc_mode"], 1)
        self.assertAlmostEqual(snap["memory"]["mem1Free"], 14.25, places=2)
        self.assertAlmostEqual(snap["memory"]["heapFree"], 412.50, places=2)

    def test_ftp_atomic_upload_verify_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_v1 = Path(tmp) / "app.rpx"
            src_v2 = Path(tmp) / "app2.rpx"
            src_v1.write_bytes(b"V1_PAYLOAD_" * 100)
            src_v2.write_bytes(b"V2_PAYLOAD_" * 120)

            ftp = FakeFTP()
            dest = "/fs/vol/external01/wiiu/apps/OpenBRDev/app.rpx"
            net.upload(ftp, src_v1, dest, verify_sha256=True)
            self.assertEqual(ftp.files[dest], src_v1.read_bytes())

            # Upgrade keeps .previous backup and verifies SHA-256
            net.upload(ftp, src_v2, dest, verify_sha256=True)
            self.assertEqual(ftp.files[dest], src_v2.read_bytes())
            self.assertEqual(ftp.files[dest + ".previous"], src_v1.read_bytes())

            # Rollback restores previous file when rename(temp -> dest) fails
            ftp_fail = FakeFTP(fail_second_rename=True)
            ftp_fail.dirs.add("/fs/vol/external01/wiiu/apps/OpenBRDev")
            ftp_fail.files[dest] = src_v1.read_bytes()
            with self.assertRaises(ftplib.error_temp):
                net.upload(ftp_fail, src_v2, dest, verify_sha256=True)
            self.assertEqual(ftp_fail.files[dest], src_v1.read_bytes())
            self.assertEqual([k for k in ftp_fail.files if ".upload-" in k], [])

            # SHA-256 mismatch aborts before touching destination and cleans temp file
            ftp_corrupt = FakeFTP(corrupt_on_readback=True)
            ftp_corrupt.dirs.add("/fs/vol/external01/wiiu/apps/OpenBRDev")
            ftp_corrupt.files[dest] = src_v1.read_bytes()
            with self.assertRaises(ValueError):
                net.upload(ftp_corrupt, src_v2, dest, verify_sha256=True)
            self.assertEqual(ftp_corrupt.files[dest], src_v1.read_bytes())
            self.assertEqual([k for k in ftp_corrupt.files if ".upload-" in k], [])

    def test_live_udp_control_and_dashboard(self):
        # Mock Wii U UDP control port responding with cmd_ack
        ctl_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        ctl_sock.bind(("127.0.0.1", 0))
        ctl_port = ctl_sock.getsockname()[1]
        stop_evt = threading.Event()

        def responder():
            ctl_sock.settimeout(0.1)
            while not stop_evt.is_set():
                try:
                    data, addr = ctl_sock.recvfrom(1024)
                except socket.timeout:
                    continue
                reply = f"OBR1 aabbccdd 1 42 cmd_ack ok={data.decode()}".encode()
                ctl_sock.sendto(reply, addr)

        t = threading.Thread(target=responder, daemon=True)
        t.start()
        try:
            ack = net.send_control_command("127.0.0.1", "PING", control_port=ctl_port, timeout=1.0)
            self.assertIsNotNone(ack)
            self.assertEqual(ack["text"], "ok=PING")

            # Dashboard HTTP server GET /api/telemetry and POST /api/cmd
            cap = net.Capture()
            cap.accept(net.parse_packet(b"OBR1 aabbccdd 1 10 heartbeat frame=99 stage=update detail=ok stalled_ms=0 gpu_pending=0 swaps=1 flips=1 dropped=0"), "127.0.0.1")
            server = net.start_dashboard_server(cap, 0, ctl_port, default_host="127.0.0.1")
            http_port = server.server_address[1]
            try:
                with urlopen(f"http://127.0.0.1:{http_port}/api/telemetry", timeout=2) as r:
                    snap = json.loads(r.read().decode())
                    self.assertEqual(snap["heartbeat"]["frame"], 99)
                req = Request(
                    f"http://127.0.0.1:{http_port}/api/cmd",
                    data=json.dumps({"cmd": "MEM"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req, timeout=2) as r:
                    resp = json.loads(r.read().decode())
                    self.assertEqual(resp.get("ack"), "ok=MEM")
            finally:
                server.shutdown()
                server.server_close()
        finally:
            stop_evt.set()
            t.join(timeout=1.0)
            ctl_sock.close()


if __name__ == "__main__":
    unittest.main()
