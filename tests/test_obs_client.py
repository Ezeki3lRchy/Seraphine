"""A loopback OBS v5 stand-in. No OBS process, settings or game client needed."""

import asyncio
from contextlib import aclosing
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import WSMessage, WSMsgType
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.lol import obs_client as obs


class ObsTransport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hello = {"op": 0, "d": {"rpcVersion": 1}}
        self.messages = asyncio.Queue()
        self.disconnected = asyncio.Event()
        self.redirects = 0
        self.redirect = False
        app = web.Application()
        app.router.add_get("/", self._connect)
        app.router.add_get("/redirected", self._redirected)
        server = TestServer(app, host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.port = server.port

    async def _redirected(self, request):
        self.redirects += 1
        return web.Response()

    async def _connect(self, request):
        if self.redirect:
            raise web.HTTPFound("/redirected")
        self.ws = web.WebSocketResponse(protocols=("obswebsocket.json",))
        await self.ws.prepare(request)
        await self.ws.send_json(self.hello)
        async for msg in self.ws:
            self.messages.put_nowait(msg.json())
        self.disconnected.set()
        return self.ws

    async def _next_request(self):
        return await asyncio.wait_for(self.messages.get(), 20)

    async def _identify(self, password=""):
        self.stream = await self.enterAsyncContext(aclosing(obs.events(self.port, password)))
        self.initial = asyncio.create_task(anext(self.stream))
        identify = await self._next_request()
        self.assertEqual(self.ws.ws_protocol, "obswebsocket.json")
        self.assertEqual(identify["op"], 1)
        return identify["d"]

    async def _identified(self):
        await self.ws.send_json({"op": 2, "d": {"negotiatedRpcVersion": 1}})
        request = await self._next_request()
        self.assertEqual(request["op"], 6)
        self.assertEqual(request["d"]["requestType"], "GetRecordStatus")
        return request["d"]

    async def _reply(self, request, result, success=True):
        await self.ws.send_json({"op": 7, "d": {
            "requestId": request["requestId"], "requestType": request["requestType"],
            "requestStatus": {"result": success, "code": 100 if success else 204},
            "responseData": result}})

    async def _ready(self, active=False):
        self.assertEqual(await self._identify(), {"rpcVersion": 1, "eventSubscriptions": 64})
        await self._reply(await self._identified(), {"outputActive": active})
        self.assertEqual(await self.initial, ("active" if active else "idle", ""))

    async def _state(self, state, path=None):
        await self.ws.send_json({"op": 5, "d": {"eventType": "RecordStateChanged", "eventData": {
            "outputState": "OBS_WEBSOCKET_OUTPUT_" + state, "outputPath": path}}})

    async def _stop(self, path):
        await self._state("STOPPED", path)
        self.assertEqual(await anext(self.stream), ("ended", path))
        result = asyncio.create_task(anext(self.stream))
        request = await self._next_request()
        self.assertEqual(request["op"], 6)
        self.assertEqual(request["d"]["requestType"], "GetProfileParameter")
        self.assertEqual(request["d"]["requestData"], {"parameterCategory": "Video", "parameterName": "AutoRemux"})
        return result, request["d"]

    async def test_challenge_response_and_already_recording(self):
        self.hello["d"]["authentication"] = {"challenge": "challenge", "salt": "salt"}
        self.assertEqual(await self._identify("password"), {
            "rpcVersion": 1, "eventSubscriptions": 64, "authentication": "zTM5ki6L2vVvBQiTG9ckH1Lh64AbnCf6XZ226UmnkIA="})
        await self._reply(await self._identified(), {"outputActive": True, "outputPaused": True})
        self.assertEqual(await self.initial, ("active", ""))

    async def test_auth_required_without_password(self):
        self.hello["d"]["authentication"] = {"challenge": "challenge", "salt": "salt"}
        with self.assertRaises(obs.ObsAuthError):
            await anext(obs.events(self.port, ""))
        self.assertTrue(self.messages.empty())

    async def test_auth_rejected(self):
        self.hello["d"]["authentication"] = {"challenge": "challenge", "salt": "salt"}
        await self._identify("wrong")
        await self.ws.close(code=4009)
        with self.assertRaises(obs.ObsAuthError):
            await self.initial
        self.assertTrue(self.messages.empty())

    async def test_auth_close_frame_survives_failure_to_acknowledge_it(self):
        ws = Mock(close_code=1006)
        ws.receive = AsyncMock(return_value=WSMessage(WSMsgType.CLOSE, 4009, ""))
        with self.assertRaises(obs.ObsAuthError):
            await obs._receive(ws)
        # A different close code remains a reconnectable transport failure.
        ws.receive.return_value = WSMessage(WSMsgType.CLOSE, 1001, "")
        with self.assertRaises(ConnectionError) as error:
            await obs._receive(ws)
        self.assertNotIsInstance(error.exception, obs.ObsAuthError)

    async def test_hotkeys_ignore_pause_and_other_outputs(self):
        await self._ready()
        await self._state("STARTING")
        await self._state("STARTED", "D:/first.mkv")
        self.assertEqual(await anext(self.stream), ("start", "D:/first.mkv"))
        await self._state("PAUSED")
        await self.ws.send_json({"op": 5, "d": {"eventType": "StreamStateChanged", "eventData": {}}})
        await self._state("RESUMED")
        await self.ws.send_json({"op": 5, "d": {"eventType": "RecordFileChanged",
                                                "eventData": {"newOutputPath": "D:/分段 2.mkv"}}})
        self.assertEqual(await anext(self.stream), ("split", "D:/分段 2.mkv"))
        await self._state("STOPPING", "premature.mkv")
        event, request = await self._stop("D:/分段 2.mkv")
        await self._reply(request, {"parameterValue": "false", "defaultParameterValue": "true"})
        self.assertEqual(await event, ("stop", "D:/分段 2.mkv"))
        self.assertTrue(self.messages.empty())

    async def test_recording_transitions_while_waiting_for_both_requests(self):
        await self._identify()
        snapshot = await self._identified()
        await self._state("STARTED")
        await self._reply(snapshot, {"outputActive": True})
        self.assertEqual(await self.initial, ("idle", ""))
        self.assertEqual(await anext(self.stream), ("start", ""))
        stopping, profile = await self._stop("first.mkv")
        await self._state("STARTED")
        await self._reply(profile, {"parameterValue": None, "defaultParameterValue": None})
        self.assertEqual(await stopping, ("stop", "first.mkv"))
        self.assertEqual(await anext(self.stream), ("start", ""))
        stopping, request = await self._stop("second.mkv")
        self.assertNotEqual(profile["requestId"], request["requestId"])
        await self._reply(request, {"parameterValue": "true"})
        self.assertEqual(await stopping, ("remux", "second.mkv"))

    async def test_unknown_profile_or_error_never_allows_rename(self):
        await self._ready()
        for reply, success in (({}, True), ({"parameterValue": None}, True),
                               ({"parameterValue": "unknown"}, True), ({"parameterValue": "false"}, False)):
            with self.subTest(profile=reply, success=success):
                await self._state("STARTED")
                self.assertEqual(await anext(self.stream), ("start", ""))
                stopping, request = await self._stop("video.mkv")
                await self._reply(request, reply, success)
                self.assertEqual(await stopping, ("remux", "video.mkv"))

    async def test_disconnect_after_stop_preserves_path_without_rename(self):
        await self._ready(active=True)
        stopping, _ = await self._stop("video.mkv")
        await self.ws.close()
        self.assertEqual(await stopping, ("remux", "video.mkv"))
        with self.assertRaises(ConnectionError):
            await anext(self.stream)

    async def test_invalid_status(self):
        await self._identify()
        await self._reply(await self._identified(), {"outputActive": "false"})
        with self.assertRaises(ValueError):
            await self.initial

    async def test_profile_timeout_prevents_rename(self):
        await self._ready(active=True)
        with patch.object(obs, "_TIMEOUT", 0.2):
            stopping, _ = await self._stop("video.mkv")
            self.assertEqual(await stopping, ("remux", "video.mkv"))
            with self.assertRaises(TimeoutError):
                await anext(self.stream)

    async def test_unrelated_response_id(self):
        await self._ready(active=True)
        stopping, request = await self._stop("video.mkv")
        await self._reply(dict(request, requestId="other"), {"parameterValue": "false"})
        self.assertEqual(await stopping, ("remux", "video.mkv"))
        with self.assertRaises(ValueError):
            await anext(self.stream)

    async def test_invalid_stop_path_breaks_stream(self):
        await self._ready(active=True)
        await self._state("STOPPED", None)
        with self.assertRaises(ValueError):
            await anext(self.stream)

    async def test_malformed_state_breaks_stream_before_reusing_a_stale_start(self):
        await self._ready(active=True)
        await self.ws.send_json({"op": 5, "d": {"eventType": "RecordStateChanged", "eventData": {}}})
        with self.assertRaises(ValueError):
            await anext(self.stream)

    async def test_stop_during_connection_has_no_invented_start(self):
        await self._identify()
        snapshot = await self._identified()
        await self._state("STOPPED", "early.mkv")
        await self._reply(snapshot, {"outputActive": False})
        self.assertEqual(await self.initial, ("active", ""))
        self.assertEqual(await anext(self.stream), ("ended", "early.mkv"))
        event = asyncio.create_task(anext(self.stream))
        profile = await self._next_request()
        await self._reply(profile["d"], {"parameterValue": "0"})
        self.assertEqual(await event, ("stop", "early.mkv"))

    async def test_short_recordings_queued_during_replies_stay_in_order(self):
        await self._ready()
        await self._state("STARTED")
        self.assertEqual(await anext(self.stream), ("start", ""))
        stop, request = await self._stop("video-0.mkv")
        for index in range(1, 41):
            await self._state("STARTED")
            await self._state("STOPPED", f"video-{index}.mkv")
        await self._reply(request, {"parameterValue": "false"})
        self.assertEqual(await stop, ("stop", "video-0.mkv"))
        for index in range(1, 41):
            self.assertEqual(await anext(self.stream), ("start", ""))
            self.assertEqual(await anext(self.stream), ("ended", f"video-{index}.mkv"))
            stop = asyncio.create_task(anext(self.stream))
            request = await self._next_request()
            self.assertEqual(request["d"]["requestType"], "GetProfileParameter")
            await self._reply(request["d"], {"parameterValue": "true" if index % 2 else "false"})
            self.assertEqual(await stop, ("remux" if index % 2 else "stop", f"video-{index}.mkv"))
        self.assertTrue(self.messages.empty())

    async def test_redirect_never_followed(self):
        self.redirect = True
        with self.assertRaises(ConnectionError):
            await anext(obs.events(self.port, ""))
        self.assertEqual(self.redirects, 0)

    async def test_invalid_ports_rejected_before_connect(self):
        for port in (True, 0, 65536, "4455@example.org"):
            with self.assertRaises(ValueError):
                await anext(obs.events(port, ""))

    async def test_idle_wait_is_cancellable_without_extra_requests(self):
        await self._ready()
        waiting = asyncio.create_task(anext(self.stream))
        await asyncio.sleep(0.05)
        self.assertFalse(waiting.done())
        self.assertTrue(self.messages.empty())
        waiting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiting
        await asyncio.wait_for(self.disconnected.wait(), 20)
        self.assertTrue(self.ws.closed)
