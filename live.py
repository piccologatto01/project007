"""Один веб-сокет управляет одной проверкой до её сохранения."""

import asyncio
import logging

from fastapi import WebSocketDisconnect

import service


class LiveCheck:
    def __init__(self, socket):
        self.socket = socket
        self.ready = asyncio.Event()
        self.ready.set()
        self.saving = False
        self.lock = asyncio.Lock()
        self.count = 0

    async def send(self, kind, **data):
        async with self.lock:
            if kind == 'page':
                self.count += 1
            message = dict(type=kind, done=self.count, **data)
            await self.socket.send_json(message)

    async def control(self):
        while True:
            command = await self.socket.receive_text()
            if self.saving:
                continue
            if command == 'cancel':
                return
            await self.set_pause(command)

    async def set_pause(self, command):
        if command == 'pause':
            self.ready.clear()
            await self.send('paused')
        elif command == 'resume':
            self.ready.set()
            await self.send('resumed')

    async def run(self, data):
        await self.send('started', limit=data.limit)
        job = service.check(**data.model_dump(), flow=self)
        task = asyncio.create_task(job)
        control = asyncio.create_task(self.control())
        try:
            await self.finish(task, control)
        finally:
            control.cancel()
            if not self.saving:
                task.cancel()
            await asyncio.gather(task, control, return_exceptions=True)

    async def finish(self, task, control):
        await asyncio.wait([task, control],
                           return_when=asyncio.FIRST_COMPLETED)
        if control.done() and not self.saving and not task.done():
            control.result()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return await self.send('cancelled')
        report = await task
        await self.send('complete', id=report['id'])


async def handle(socket, model):
    await socket.accept()
    try:
        data = model.model_validate_json(await socket.receive_text())
        await LiveCheck(socket).run(data)
    except WebSocketDisconnect:
        return
    except ValueError:
        await socket.send_json(dict(type='error', detail='Проверь параметры'))
    except Exception:
        await report_failure(socket)
    await socket.close()


async def report_failure(socket):
    logging.exception('Проверка прервана')
    await socket.send_json(dict(type='error', detail='Сбой проверки'))
