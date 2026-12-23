"""Тайминги реального запроса. Для каждого GET открываем новое соединение."""

import asyncio
import ipaddress
import socket
import ssl
from contextvars import ContextVar
from datetime import datetime, timezone
from time import perf_counter

import httpcore
import httpx

current = ContextVar('current_request')


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


def public_ip(address):
    ip = ipaddress.ip_address(address)
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


async def addresses(host, port):
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips = list(dict.fromkeys(record[4][0] for record in records))
    if not ips or not all(public_ip(ip) for ip in ips):
        raise ValueError('Нужен публичный адрес сайта')
    return sorted(ips, key=lambda ip: ':' in ip)


async def connect(backend, ips, options):
    for address in ips:
        try:
            return await backend(host=address, **options)
        except (httpcore.ConnectError, httpcore.ConnectTimeout):
            if address == ips[-1]:
                raise


class TimedBackend(httpcore.AnyIOBackend):
    async def connect_tcp(self, host, **options):
        metrics = current.get()
        start = perf_counter()
        ips = await addresses(host, options['port'])
        metrics['dns_ms'] = elapsed(start)
        # Подключаемся к проверенному IP, сохраняя исходное имя для TLS.
        start = perf_counter()
        stream = await connect(super().connect_tcp, ips, options)
        metrics['tcp_ms'] = elapsed(start)
        return TimedStream(stream)


class TimedStream(httpcore.AsyncNetworkStream):
    def __init__(self, stream):
        self.stream = stream

    async def start_tls(self, **options):
        start = perf_counter()
        self.stream = await self.stream.start_tls(**options)
        data = current.get()
        data['tls_ms'] = elapsed(start)
        tls = self.get_extra_info('ssl_object')
        if tls:
            data['tls_version'] = tls.version()
            end = ssl.cert_time_to_seconds(tls.getpeercert()['notAfter'])
            data['cert_expires'] = datetime.fromtimestamp(
                end, timezone.utc).isoformat()
        return self

    async def read(self, *args, **kwargs):
        block = await self.stream.read(*args, **kwargs)
        data = current.get()
        if block and data.get('ttfb_ms') is None:
            data['ttfb_ms'] = elapsed(data['start'])
        return block

    async def write(self, *args, **kwargs):
        await self.stream.write(*args, **kwargs)

    def get_extra_info(self, key):
        return self.stream.get_extra_info(key)

    async def aclose(self):
        await self.stream.aclose()


def transport():
    # Адаптер для закреплённых версий httpx и httpcore.
    adapter = httpx.AsyncHTTPTransport(
        limits=httpx.Limits(max_keepalive_connections=0, max_connections=8))
    adapter._pool._network_backend = TimedBackend()
    return adapter
