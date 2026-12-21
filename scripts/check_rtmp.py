"""Test a Mac receiver from a second device. No stream URL, key or media required."""

import argparse
import ipaddress
import socket
import sys


def check(host):
    try:
        address = ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        raise ValueError("Enter only the Mac's IPv4 address, without the RTMP URL.") from None
    if not any(
        address in ipaddress.ip_network(network)
        for network in (
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "100.64.0.0/10",
            "127.0.0.1/32",
        )
    ):
        raise ValueError("Use the Mac's private IPv4 address.")
    with socket.create_connection((str(address), 1935), timeout=5) as sock:
        print("TCP port 1935 accepted the connection.", flush=True)
        # RTMP simple handshake. Stop before creating a session or publishing.
        sock.sendall(b"\x03" + bytes(1536))
        reply = sock.makefile("rb")
        with reply:
            handshake = reply.read(3073)
        if len(handshake) != 3073 or handshake[0] != 3:
            raise ValueError("The receiver did not send an RTMP 3 handshake.")
        sock.sendall(handshake[1:1537])
        print("RTMP handshake passed. The stream key and media were not tested.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address", help="Mac IPv4 address only")
    try:
        check(parser.parse_args().address)
    except (ValueError, OSError) as error:
        print(f"Receiver test failed — {error}", file=sys.stderr)
        sys.exit(1)
