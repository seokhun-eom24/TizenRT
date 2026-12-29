#!/usr/bin/env python3
"""Run ostest through the QEMU serial console and record its result."""
import sys
from pathlib import Path

import pexpect


class UartLog:
    def __init__(self, artifact):
        self.artifact = artifact

    def write(self, data):
        self.artifact.write(data)
        # CR and NUL are guest console controls; strip them for readable live CI logs.
        sys.stdout.buffer.write(data.translate(None, b"\r\x00"))

    def flush(self):
        self.artifact.flush()
        sys.stdout.buffer.flush()


def run(launcher, log, poweroff, qemu_args):
    # The ostest configurations start the test at boot.
    with pexpect.spawn("bash", [launcher, *qemu_args], echo=False) as guest:
        guest.logfile_read = log
        stage = "user_main completion"
        try:
            fatal = rb"Assertion failed|qemu: fatal:"
            status_line = rb"ostest_main: Exiting with status (-?\d+)\r*\n"
            event = guest.expect([b"user_main: Exiting", fatal, status_line], timeout=1800)
            if event == 2:
                return False, "ostest_main exited before user_main completion"
            if event == 0:
                stage = "ostest_main exit status"
                event = guest.expect([status_line, fatal], timeout=600)
            if event == 1:
                guest.expect([pexpect.EOF, pexpect.TIMEOUT], timeout=5)
                return False, "Guest assertion or QEMU fatal error during ostest"
            if int(guest.match.group(1)) != 0:
                return False, "ostest_main exited with status " + guest.match.group(1).decode()
            stage = "QEMU poweroff"
            if not poweroff:
                # Ctrl-a x exits the -nographic console after the final result.
                stage = "QEMU console exit"
                guest.send(b"\x01x")
            guest.expect(pexpect.EOF, timeout=60)
            guest.close()
            if guest.signalstatus is not None:
                return False, f"QEMU terminated by signal {guest.signalstatus}"
            if guest.exitstatus != 0:
                return False, f"QEMU exited with status {guest.exitstatus}"
        except pexpect.EOF:
            return False, "QEMU exited before " + stage
        except pexpect.TIMEOUT:
            return False, "Timed out waiting for " + stage
    return True, "ostest completed with status 0"


def scan_errors(log_path):
    body = Path(log_path).read_text(errors="replace")
    patterns = ("ERROR", "Assertion failed", "qemu: fatal", "Thread order unexpected")
    return [line.rstrip("\r") for line in body.splitlines()
            if any(pattern in line for pattern in patterns)]


def main(launcher, output, *qemu_args):
    poweroff = "CONFIG_TESTING_OSTEST_POWEROFF=y" in Path("os/.config").read_text().splitlines()
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / "ostest-uart.log"
    with log_path.open("wb") as log:
        success, result = run(launcher, UartLog(log), poweroff, qemu_args)
    failures = scan_errors(log_path)
    if success and failures:
        success = False
        result = "ostest completed but logged " + str(len(failures)) + " error lines"
    diag_path = directory / "ostest-diag.txt"
    with diag_path.open("w") as diag:
        diag.write(result + "\n")
        for line in failures[:20]:
            diag.write("    " + line + "\n")
    print(result)
    for line in failures[:20]:
        print("    " + line)
    (directory / "ostest.txt").write_text(result + "\n")
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
