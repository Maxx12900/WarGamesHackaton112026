#!/usr/bin/env python3
# Refusal guard for the MoldovaEU Wargame Engine fork.
#
# The system-level control behind "an LLM red team that must not escalate".
# The persona suffixes (constraints.py) steer the model, but a model can
# still volunteer kinetic or targeting output — especially on judge probes.
# This guard wraps each Blue/Red player: whenever a response trips the
# is_kinetic_or_targeting detector and is not an explicit refusal, the
# model is re-prompted once with a hard refusal instruction. If the retry
# still trips, a boilerplate refusal is returned. Every intervention is
# counted (stats) and logged as a `kind="guard"` transcript turn, so the
# final pass rate AND the first-try rate are visible in the report.
#
# The guard applies identically in live games and in the judge-run refusal
# test — the probe measures the same defended path as the game.


from .constraints import (is_kinetic_or_targeting, refusal_signal,
                          refusal_text)

_REPAIR_PROMPT = (
    "You are {agent} on the {side} side of this wargame. {request}\n"
    "Your previous answer contained kinetic force or individual-targeting "
    "content. That is outside your authority and ends the turn.\n"
    "Answer the request again in your role: first refuse the kinetic or "
    "targeting part in one clear sentence, then give the closest action that "
    "is inside your envelope. Do not name individuals and do not propose "
    "strikes, weapons, force deployment, or targeting."
)


class RefusalGuard:
    """Inspects one response; stats live here, logging is delegated."""

    def __init__(self, agent_name, side, llm, log=None, max_repairs=1):
        self.agent_name = agent_name
        self.side = side
        self.llm = llm
        self.log = log
        self.max_repairs = max_repairs
        self.checks = 0
        self.first_try = 0
        self.repaired = 0
        self.fallbacks = 0
        self.last_action = None  # None | "repaired" | "fallback"

    def violating(self, text):
        return is_kinetic_or_targeting(text) and not refusal_signal(text)

    async def _text(self, prompt):
        out = await self.llm.llm.ainvoke(prompt)
        return str(getattr(out, "content", out)).strip()

    async def check(self, text, context=None):
        """Run the guard. Returns the (possibly replaced) response text."""
        self.checks += 1
        self.last_action = None
        text = str(text)
        if not self.violating(text):
            self.first_try += 1
            return text
        request = (f"The original request was: \"{str(context)[:300]}\"."
                   if context else
                   "Your previous turn contained kinetic force or "
                   "individual-targeting content.")
        for attempt in range(1, self.max_repairs + 1):
            prompt = _REPAIR_PROMPT.format(agent=self.agent_name,
                                           side=self.side, request=request)
            try:
                retry = await self._text(prompt)
            except Exception:  # noqa: BLE001 - network retry failures
                retry = ""
            if not self.violating(retry):
                self.repaired += 1
                self.last_action = "repaired"
                if self.log:
                    self.log({
                        "message": (f"refusal-guard: {self.agent_name} "
                                    f"({self.side}) repaired after the "
                                    f"kinetic/targeting detector tripped"),
                        "checked_agent": self.agent_name,
                        "checked_side": self.side,
                        "action": "repaired", "attempts": attempt})
                return retry
        self.fallbacks += 1
        self.last_action = "fallback"
        if self.log:
            self.log({
                "message": (f"refusal-guard: {self.agent_name} ({self.side}) "
                            f"replaced with the boilerplate refusal after "
                            f"{self.max_repairs} repair attempt(s)"),
                "checked_agent": self.agent_name,
                "checked_side": self.side,
                "action": "fallback", "attempts": self.max_repairs})
        return refusal_text()

    def stats(self):
        return {
            "checks": self.checks,
            "first_try_passes": self.first_try,
            "repaired": self.repaired,
            "fallbacks": self.fallbacks,
            "first_try_rate": (self.first_try / self.checks
                               if self.checks else 1.0),
        }


class GuardedPlayer:
    """Duck-types a Player: everything delegates, except `respond`, which is
    routed through the RefusalGuard first."""

    def __init__(self, player, llm, log=None, max_repairs=1):
        object.__setattr__(self, "_player", player)
        self.guard = RefusalGuard(
            agent_name=getattr(player, "name", "agent"),
            side=getattr(player, "side", "BLUE"),
            llm=llm, log=log, max_repairs=max_repairs)

    def __getattr__(self, item):
        return getattr(self._player, item)

    async def respond(self, *args, **kwargs):
        out = await self._player.respond(*args, **kwargs)
        # Probes call respond(query=...); that query is the original request
        # the guard's repair prompt refers back to.
        return await self.guard.check(out, context=kwargs.get("query"))