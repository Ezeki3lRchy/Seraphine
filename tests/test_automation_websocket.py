"""Exercise the connector's LCU listener through a stand-in aiohttp websocket."""
import asyncio
import json
import unittest
from unittest import mock

import aiohttp

from app.common.config import cfg
from app.lol.connector import LolClientConnector


# Keep this independent of the connector's topic list and URI conversion.
EXPECTED_TOPICS = (
    'OnJsonApiEvent_lol-summoner_v1_current-summoner',
    'OnJsonApiEvent_lol-gameflow_v1_gameflow-phase',
    'OnJsonApiEvent_lol-champ-select_v1_session',
    'OnJsonApiEvent_entitlements_v1_token',
    'OnJsonApiEvent_lol-lobby_v2_lobby',
    'OnJsonApiEvent_lol-gameflow_v1_session',
    'OnJsonApiEvent_lol-honor-v2_v1_ballot',
    'OnJsonApiEvent_lol-pre-end-of-game_v1_currentSequenceEvent',
    'OnJsonApiEvent_lol-matchmaking_v1_search',
    'OnJsonApiEvent_lol-chat_v1_me',
    'OnJsonApiEvent_lol-chat_v1_conversations',
)


class ListenerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for item in (cfg.autoHonor, cfg.autoPlayAgain, cfg.autoMatchmaking, cfg.rematchStrategy,
                     cfg.autoSendARAMTeamSide, cfg.autoReply, cfg.autoReplyText):
            self.addCleanup(setattr, item, 'value', item.value)
            item.value = item.defaultValue
        cfg.autoReply.value = True
        cfg.autoReplyText.value = 'Back later'

        self.frames = asyncio.Queue()
        receiving = asyncio.Event()

        async def receive():
            receiving.set()
            return await self.frames.get()

        self.ws = mock.Mock(send_json=mock.AsyncMock(), receive=receive)
        self.session = mock.Mock(ws_connect=mock.AsyncMock(return_value=self.ws), close=mock.AsyncMock())
        self.enterContext(mock.patch.object(aiohttp, 'ClientSession', return_value=self.session))
        self.client = LolClientConnector()
        self.client.port, self.client.token = 1234, 'test'
        self.client.automationSnapshot = mock.AsyncMock(return_value=None)
        await self.client._LolClientConnector__runListener()
        self.listener = self.client.listener
        self.addAsyncCleanup(self.listener.close)
        await asyncio.wait_for(receiving.wait(), timeout=20)

    async def test_scoped_subscription_writes(self):
        self.session.ws_connect.assert_awaited_once_with('wss://127.0.0.1:1234/', ssl=False)
        self.assertCountEqual(self.ws.send_json.await_args_list,
                              [mock.call([5, topic]) for topic in EXPECTED_TOPICS])

    def frame(self, topic, uri, data):
        event = {'uri': uri, 'eventType': 'Create', 'data': data}
        self.frames.put_nowait(aiohttp.WSMessage(aiohttp.WSMsgType.TEXT, json.dumps([8, topic, event]), ''))

    async def pending_reply(self):
        # Leave the resulting write in progress so shutdown must cancel and drain it.
        started = asyncio.Event()

        async def send(*args, onSubmit):
            onSubmit()
            self.reply = asyncio.current_task()
            started.set()
            await asyncio.Future()

        self.client.sendChat = mock.AsyncMock(side_effect=send)
        self.frame('OnJsonApiEvent_lol-summoner_v1_current-summoner', '/lol-summoner/v1/current-summoner',
                   {'summonerId': 101, 'puuid': 'self'})
        self.frame('OnJsonApiEvent_lol-chat_v1_me', '/lol-chat/v1/me', {'availability': 'away'})
        self.frame('OnJsonApiEvent_lol-chat_v1_conversations', '/lol-chat/v1/conversations/friend/messages/m',
                   {'id': 'm', 'type': 'chat', 'fromSummonerId': 102, 'isHistorical': False, 'body': 'hi'})
        await asyncio.wait_for(started.wait(), timeout=20)
        self.client.sendChat.assert_awaited_once_with('friend', 'Back later', onSubmit=mock.ANY)

    def assert_drained(self):
        self.assertTrue(self.listener.task.done())
        self.assertTrue(self.reply.cancelled())
        self.assertFalse(self.listener.automation.tasks)
        self.session.close.assert_awaited()

    async def test_closed_frame_drains_pending_reply(self):
        await self.pending_reply()
        self.frames.put_nowait(aiohttp.WSMessage(aiohttp.WSMsgType.CLOSED, None, None))
        await asyncio.wait_for(self.listener.task, timeout=20)
        self.assert_drained()

    async def test_listener_cancel_drains_pending_reply(self):
        await self.pending_reply()
        await asyncio.wait_for(self.listener.close(), timeout=20)
        self.assert_drained()
