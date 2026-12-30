"""Loopback OBS WebSocket v5 recording events and opt-in match controls."""

import asyncio
from base64 import b64encode
from collections import deque
from hashlib import sha256
from itertools import count

import aiohttp


_TIMEOUT = 5
_OUTPUTS = 1 << 6


class ObsAuthError(ConnectionError):
    """OBS authentication failed or differs from the local settings."""


async def _reject_redirect(session, context, params):
    # ws_connect in aiohttp 3.10 follows HTTP redirects before the upgrade.
    params.response.close()
    raise ConnectionError("OBS redirected the WebSocket handshake")


async def _receive(ws):
    msg = await ws.receive()
    if msg.type != aiohttp.WSMsgType.TEXT:
        # aiohttp's automatic close reply can fail after OBS has already
        # sent 4009, replacing ws.close_code with 1006. Trust the wire code.
        code = msg.data if msg.type == aiohttp.WSMsgType.CLOSE else ws.close_code
        if code == 4009:
            raise ObsAuthError()
        raise ConnectionError("OBS WebSocket closed or sent a non-text frame")
    packet = msg.json()
    if (not isinstance(packet, dict) or type(packet.get("op")) is not int
            or not isinstance(packet.get("d"), dict)):
        raise ValueError("Invalid OBS envelope")
    return packet["op"], packet["d"]


async def _identify(ws, password, *, require_auth=False):
    op, hello = await _receive(ws)
    if op != 0 or type(hello.get("rpcVersion")) is not int or hello["rpcVersion"] < 1:
        raise ValueError("Expected OBS Hello")
    data = {"rpcVersion": 1, "eventSubscriptions": _OUTPUTS}
    if require_auth and "authentication" not in hello:
        raise ObsAuthError()
    if "authentication" in hello:
        auth = hello["authentication"]
        if not isinstance(auth, dict) or not all(isinstance(auth.get(k), str) and auth[k]
                                                 for k in ("salt", "challenge")):
            raise ValueError("Invalid OBS challenge")
        if not password:
            raise ObsAuthError()
        secret = b64encode(sha256((password + auth["salt"]).encode()).digest())
        data["authentication"] = b64encode(sha256(secret + auth["challenge"].encode()).digest()).decode()
    await ws.send_json({"op": 1, "d": data})
    op, reply = await _receive(ws)
    if op != 2 or reply.get("negotiatedRpcVersion") != 1:
        raise ValueError("Expected OBS Identified")


def _event(data):
    kind = data.get("eventType")
    if kind not in ("RecordStateChanged", "RecordFileChanged"):
        return None
    fields = data.get("eventData")
    if not isinstance(fields, dict):
        raise ValueError("Invalid OBS event")
    if kind == "RecordFileChanged":
        event, path = "split", fields.get("newOutputPath")
    else:
        # outputActive also goes false on pause and STOPPING.
        state = fields.get("outputState")
        if not isinstance(state, str) or not state:
            raise ValueError("Missing OBS recording state")
        if state in ("OBS_WEBSOCKET_OUTPUT_STARTING", "OBS_WEBSOCKET_OUTPUT_STOPPING"):
            return ("starting" if state.endswith("_STARTING") else "stopping"), ""
        if state == "OBS_WEBSOCKET_OUTPUT_STARTED":
            # Older v5 servers only supply outputPath at STOPPED.
            start_path = fields.get("outputPath")
            if start_path is not None and not isinstance(start_path, str):
                raise ValueError("Invalid OBS start path")
            return "start", start_path or ""
        if state in ("OBS_WEBSOCKET_OUTPUT_PAUSED", "OBS_WEBSOCKET_OUTPUT_RESUMED"):
            return ("pause" if state.endswith("_PAUSED") else "resume"), ""
        if state != "OBS_WEBSOCKET_OUTPUT_STOPPED":
            return None
        event, path = "stop", fields.get("outputPath")
    if not isinstance(path, str) or not path:
        raise ValueError("Missing OBS output path")
    return event, path


async def _request(ws, enqueue, request_id, name, params=None, *, first=None):
    """Read events through one outstanding request. None means rejection, {} can be success."""
    request = {"requestType": name, "requestId": str(request_id)}
    if params:
        request["requestData"] = params

    async with asyncio.timeout(_TIMEOUT):
        await ws.send_json({"op": 6, "d": request})
        while True:
            op, data = await first if first is not None else await _receive(ws)
            first = None
            if op == 5:
                event = _event(data)
                if event:
                    enqueue(*event)
                continue
            if op != 7 or data.get("requestId") != request["requestId"] or data.get("requestType") != name:
                raise ValueError("Unexpected OBS response")
            status = data.get("requestStatus")
            result = data.get("responseData", {})
            if name == "GetRecordDirectory" and isinstance(status, dict) and status.get("code") == 207:
                # NotReady: OBS can accept WebSockets before its scene collection has loaded.
                raise ConnectionError("OBS is still starting")
            if (isinstance(status, dict) and status.get("result") is True
                    and status.get("code") == 100 and isinstance(result, dict)):
                return result
            return None


def _active(status):
    if not status or type(status.get("outputActive")) is not bool:
        raise ValueError("Missing OBS recording status")
    return status["outputActive"] or status.get("outputPaused") is True


def _dispatch(packet, enqueue):
    op, data = packet
    if op != 5:
        raise ValueError("Expected OBS event")
    event = _event(data)
    if event:
        enqueue(*event)


async def _event_or_command(ws, enqueue, ids, control):
    """Wait without polling. Reuse the single socket read if a command wakes us first."""
    if control is None:
        _dispatch(await _receive(ws), enqueue)
        return
    read = asyncio.create_task(_receive(ws))
    wake = asyncio.create_task(control.ready.wait())
    try:
        await asyncio.wait((read, wake), return_when=asyncio.FIRST_COMPLETED)
        if read.done():
            _dispatch(read.result(), enqueue)
            return
        # Process any intervening hotkeys before deciding whether to send a command.
        status = await _request(ws, enqueue, next(ids), "GetRecordStatus", first=read)
        active = _active(status)
        # A hotkey event may already be buffered behind the status reply.
        # Process it before committing to a command, then check status again
        # if still needed. OBS has no per-output id for a conditional stop.
        read = asyncio.create_task(_receive(ws))
        await asyncio.sleep(0)
        if read.done():
            _dispatch(read.result(), enqueue)
            return

        command = control.take(active)
        if command:
            result = await _request(ws, enqueue, next(ids), command, first=read)
            control.reply(command, result is not None)
    finally:
        for task in (read, wake):
            if not task.done():
                task.cancel()
        await asyncio.gather(read, wake, return_exceptions=True)


def _remux_disabled(profile):
    # OBS config_get_bool returns false when the setting is absent. For a
    # fresh profile GetProfileParameter explicitly returns two null values.
    if not profile or "parameterValue" not in profile:
        return False
    value = profile["parameterValue"]
    if value is None:
        if "defaultParameterValue" not in profile:
            return False
        value = profile["defaultParameterValue"]
    return value is None or (isinstance(value, str) and value.lower() in ("false", "0"))


async def events(port, password, *, capture=None, control=None, discover=False):
    """Yield (kind, path) for one connection, optionally reporting the directory first.

    If supplied, capture(kind, path) runs once on receipt, even during a
    request, and its return value replaces the path. 'ended' and the final
    'stop' or 'remux' (link only) share the very same stop snapshot.
    """
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid OBS port")
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(_reject_redirect)
    timeout = aiohttp.ClientTimeout(total=_TIMEOUT)
    async with aiohttp.ClientSession(trace_configs=[trace], trust_env=False, timeout=timeout) as session:
        async with session.ws_connect(f"ws://127.0.0.1:{port}/", protocols=("obswebsocket.json",),
                                      timeout=1, heartbeat=30, max_msg_size=64 * 1024) as ws:
            # Local setup supplies a nonempty password exactly when OBS requires authentication.
            await asyncio.wait_for(_identify(ws, password, require_auth=discover and bool(password)), _TIMEOUT)
            pending = deque()
            ids = count()

            if discover:
                # A hotkey used before the directory is known still takes priority over
                # automation. Start indexing only from the subsequent status snapshot.
                def before_directory(kind, path):
                    if control is not None:
                        control.observed(kind)

                result = await _request(ws, before_directory, next(ids), "GetRecordDirectory")
                yield "directory", result.get("recordDirectory") if result else None

            def enqueue(kind, path):
                if control is not None:
                    control.observed(kind)
                if kind in ("starting", "stopping"):
                    return
                if kind in ("pause", "resume"):
                    # Timing-only events must not enqueue a stop, query the profile or wake the worker.
                    if capture is not None:
                        capture(kind, path)
                    return
                if len(pending) >= 128:
                    raise ValueError("OBS event backlog")
                pending.append((kind, capture(kind, path) if capture is not None else path))

            def during_snapshot(kind, path):
                if not pending and kind not in ("starting", "stopping"):
                    # The reply can already reflect the first transition.
                    enqueue("idle" if kind == "start" else "active", "")
                enqueue(kind, path)

            status = await _request(ws, during_snapshot, next(ids), "GetRecordStatus")
            active = _active(status)
            if not pending:
                enqueue("active" if active else "idle", "")
            while True:
                while not pending:
                    await _event_or_command(ws, enqueue, ids, control)
                kind, payload = pending.popleft()
                if kind == "stop":
                    yield "ended", payload
                    try:
                        profile = await _request(ws, enqueue, next(ids), "GetProfileParameter", {
                            "parameterCategory": "Video", "parameterName": "AutoRemux"})
                    except (OSError, ValueError, asyncio.TimeoutError, aiohttp.ClientError):
                        yield "remux", payload
                        raise
                    if not _remux_disabled(profile):
                        kind = "remux"
                yield kind, payload
