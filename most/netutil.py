"""Адреса компьютера в локальной сети."""
from __future__ import annotations

import ctypes
import re
import socket
from typing import NamedTuple

_TUNNEL_TYPES = {23, 53, 131}  # PPP, виртуальный (Wintun), туннель
_WIFI, _LOOPBACK = 71, 24
_VPN = re.compile(r"vpn|tap-|wintun|wireguard|tunnel|tailscale|zerotier|hamachi|radmin", re.I)


class Net(NamedTuple):
    """Сеть, к которой подключён ПК: адрес и имя подключения, как его показывает Windows."""

    ip: str
    name: str = ""


def lan_networks() -> list[Net]:
    """Сети ПК; первой идёт та, в которой скорее всего находится телефон."""
    try:
        found = sorted(_adapters(), key=_rank)
    except (OSError, AttributeError, ValueError):
        found = []
    nets = [Net(a["ip"], a["name"]) for a in found if _good(a["ip"])]
    return nets or [Net(ip) for ip in _route_ips()]


def lan_ips() -> list[str]:
    return [n.ip for n in lan_networks()]


def _good(ip: str) -> bool:
    return not ip.startswith(("127.", "169.254.", "0."))


def _rank(a: dict) -> tuple:
    """Дальше всех VPN, затем адаптеры без шлюза (VirtualBox, WSL): телефона в них нет."""
    vpn = a["type"] in _TUNNEL_TYPES or bool(_VPN.search(f"{a['name']} {a['descr']}"))
    return vpn, not a["gateway"], a["type"] != _WIFI, a["metric"]


def _route_ips() -> list[str]:
    """Запасной способ — без сведений об адаптерах."""
    ips: list[str] = []
    try:
        # UDP-«подключение» ничего не отправляет, только выбирает интерфейс
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(info[4][0])
    except OSError:
        pass
    return [ip for ip in dict.fromkeys(ips) if _good(ip)]


# --- GetAdaptersAddresses (iphlpapi) ---

class _SockAddr(ctypes.Structure):
    _fields_ = [("family", ctypes.c_ushort), ("port", ctypes.c_ushort), ("ip", ctypes.c_ubyte * 4)]


class _Address(ctypes.Structure):
    """Начало IP_ADAPTER_UNICAST_ADDRESS и IP_ADAPTER_GATEWAY_ADDRESS — у них оно общее."""


_Address._fields_ = [("length", ctypes.c_ulong), ("flags", ctypes.c_ulong),
                     ("next", ctypes.POINTER(_Address)), ("sockaddr", ctypes.POINTER(_SockAddr)),
                     ("sockaddr_len", ctypes.c_int)]


class _Adapter(ctypes.Structure):
    """Начало IP_ADAPTER_ADDRESSES_LH."""


_Adapter._fields_ = [
    ("length", ctypes.c_ulong), ("index", ctypes.c_ulong), ("next", ctypes.POINTER(_Adapter)),
    ("adapter_name", ctypes.c_char_p), ("unicast", ctypes.POINTER(_Address)),
    ("anycast", ctypes.c_void_p), ("multicast", ctypes.c_void_p), ("dns", ctypes.c_void_p),
    ("dns_suffix", ctypes.c_wchar_p), ("descr", ctypes.c_wchar_p), ("name", ctypes.c_wchar_p),
    ("mac", ctypes.c_ubyte * 8), ("mac_len", ctypes.c_ulong), ("flags", ctypes.c_ulong),
    ("mtu", ctypes.c_ulong), ("type", ctypes.c_ulong), ("status", ctypes.c_int),
    ("index6", ctypes.c_ulong), ("zones", ctypes.c_ulong * 16), ("prefix", ctypes.c_void_p),
    ("tx_speed", ctypes.c_uint64), ("rx_speed", ctypes.c_uint64), ("wins", ctypes.c_void_p),
    ("gateway", ctypes.POINTER(_Address)), ("metric", ctypes.c_ulong)]


def _ipv4(node) -> list[str]:
    ips = []
    while node:
        sa = node.contents.sockaddr
        if sa and sa.contents.family == socket.AF_INET:
            ips.append(".".join(map(str, sa.contents.ip)))
        node = node.contents.next
    return ips


def _adapters() -> list[dict]:
    """Включённые адаптеры Windows с IPv4-адресами (по записи на адрес)."""
    call = ctypes.windll.iphlpapi.GetAdaptersAddresses
    size = ctypes.c_ulong(16 * 1024)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value)
        # только IPv4, без anycast/multicast/DNS, со шлюзами
        err = call(socket.AF_INET, 0x8E, None, buf, ctypes.byref(size))
        if err != 111:  # ERROR_BUFFER_OVERFLOW — повторяем с нужным размером
            break
    if err:
        raise OSError(f"GetAdaptersAddresses: {err}")
    result = []
    node = ctypes.cast(buf, ctypes.POINTER(_Adapter))
    while node:
        a = node.contents
        if a.status == 1 and a.type != _LOOPBACK:
            gateway = any(ip != "0.0.0.0" for ip in _ipv4(a.gateway))
            result += [{"ip": ip, "name": a.name or "", "descr": a.descr or "", "type": a.type,
                        "gateway": gateway, "metric": a.metric} for ip in _ipv4(a.unicast)]
        node = a.next
    return result
