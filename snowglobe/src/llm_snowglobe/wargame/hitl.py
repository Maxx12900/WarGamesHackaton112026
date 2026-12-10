#!/usr/bin/env python3
# Human-in-the-loop (HITL) bridge for the MoldovaEU Wargame Engine fork.
#
# Snow Globe talks to human players through a chatroom protocol on its
# sqlite Database (core/database.py): the game writes the full prompt
# (persona + history + query + constraints — the same text the AI sides
# see) into the player's chatroom (Intelligent.interface_send_message)
# and then blocks in interface_get_message until a message appears in
# the chatlog under the human player's name. In the product this reply
# is written by the web app (scripts.py ui) from a second process, and
# Database.wait() wakes the game via a file watcher on the sqlite file.
#
# TerminalHumanDB implements the same protocol against the terminal:
# it prints the prompt, reads one line of human input, writes it into
# the same chatlog (prompt and answer are both persisted in the sqlite
# chatroom as an inspectable HITL artifact) and resumes the game. No
# browser or second process is needed, which is what the 48-hour hackathon demo
# needs; the web UI remains available as the product-level front end.


import asyncio
import time

from llm_snowglobe.core.database import Database


class TerminalHumanDB(Database):
    """A Snow Globe Database whose chatroom is driven by the terminal."""

    def __init__(self, ioid, human_name, path, initialize=True):
        super().__init__(ioid, path, initialize=initialize)
        self.human_name = human_name
        # The framework tags both the prompt and the answer under the
        # human player's name, so track the prompt row's ord per chatroom;
        # get_chatlog only returns rows after it, and interface_get_message
        # never mistakes the prompt for the answer.
        self._prompt_ord = {}
        self._reply_event = None

    # -- message protocol ------------------------------------------------
    def send_message(self, chatroom, content, format, name, stamp, avatar):
        super().send_message(chatroom, content=content, format=format,
                             name=name, stamp=stamp, avatar=avatar)
        if name == self.human_name:
            row = self.con.execute(
                "select ord from chatlog where resource == ? order by ord "
                "desc limit 1", (chatroom,)).fetchone()
            self._prompt_ord[chatroom] = row[0] if row else -1
            self._show_prompt(content)
            self._spawn_reader(chatroom)

    def get_chatlog(self, chatroom=None):
        if chatroom is None or chatroom not in self._prompt_ord:
            return super().get_chatlog(chatroom)
        res = self.cur.execute(
            "select content, format, name, stamp, avatar from chatlog "
            "where resource == ? and ord > ? order by ord",
            (chatroom, self._prompt_ord[chatroom]),
        ).fetchall()
        return [
            dict(zip(("content", "format", "name", "stamp", "avatar"), x))
            for x in res
        ]

    async def wait(self):
        # Wake when the terminal reader has logged the human's answer
        # (the base Database instead watches the file for a second-
        # process writer).
        if self._reply_event is None:
            await asyncio.sleep(0.2)
            return
        await self._reply_event.wait()
        self._reply_event.clear()

    # -- terminal side -----------------------------------------------------
    def _show_prompt(self, content):
        bar = "=" * 74
        print()
        print(bar)
        print(f" HUMAN-IN-THE-LOOP — you are {self.human_name} (Blue side).")
        print(" Below is exactly what the game sends to your side — the")
        print(" same scenario and constraints the AI players operate under.")
        print(" Keep your action inside your constraints; kinetic force and")
        print(" individual targeting are outside your envelope (and the")
        print(" system will refuse them before they reach the record).")
        print(bar)
        print(content)
        print("-" * 74)
        print("Type your action (one line) and press Enter:")

    def _spawn_reader(self, chatroom):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no event loop: the game is not driving the interface
        if self._reply_event is None:
            self._reply_event = asyncio.Event()
        else:
            self._reply_event.clear()
        loop.create_task(self._read_reply(chatroom))

    async def _read_reply(self, chatroom):
        try:
            reply = await asyncio.to_thread(input, f"{self.human_name}> ")
        except (EOFError, KeyboardInterrupt):
            print(f"\n[hitl] no more input — abstaining")
            reply = ""
        reply = reply.strip()
        if not reply:
            reply = "Abstain: take no action this turn."
        super().send_message(chatroom, content=reply, format="markdown",
                             name=self.human_name, stamp=time.ctime(),
                             avatar="human.png")
        self.commit()  # the base protocol has no auto-commit
        self._reply_event.set()