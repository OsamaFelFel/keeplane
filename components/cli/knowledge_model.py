"""Ask a model through the Keeplane gateway for one answer at a time (Spec 013 K1).

`keeplane knowledge build` reaches the gateway the way `keeplane code` does
(ADR 030, ADR 031 section 3): with the developer's sign-in as the bearer, the
repo's project in the ``X-Keeplane-Project-ID`` header, the gateway address the
server gave at sign-in (or ``--gateway``), and a model the server's project
policy allows. The model comes from ``--model`` or, with none, from the same
choice as a coding turn: the developer's ``keeplane use`` switch, else the
server's task-model route. The gateway checks project and model policy on every
request. Usage is counted from each answer and reported like a coding turn
(ADR 029), even when the build stops part way.
"""

import json
import re
import time
from contextlib import contextmanager
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

if __package__:
    from . import (
        coding,
        project_identity,
        request_settings,
        settings_file,
        server_connection,
        usage_journal,
        usage_relay,
    )
    from .credential_profile import ProfileError, opened
    from .project_registration import register
    from .server_connection import (
        ConnectionError,
        NoRedirects,
        SignInExpired,
        Unreachable,
        account,
        gateway_endpoint,
        models,
    )
else:
    import coding
    import project_identity
    import request_settings
    import settings_file
    import server_connection
    import usage_journal
    import usage_relay
    from credential_profile import ProfileError, opened
    from project_registration import register
    from server_connection import (
        ConnectionError,
        NoRedirects,
        SignInExpired,
        Unreachable,
        account,
        gateway_endpoint,
        models,
    )

ANSWER_LIMIT = 8 * 1024 * 1024
# A model that thinks before it answers can spend the whole token budget on the
# thinking and send no text. The one retry asks for four times the budget (at
# most RETRY_CEILING, never above the developer's own limit, never below the first
# limit) and repeats the format in a short reminder.
RETRY_FACTOR = 4
RETRY_CEILING = 32000
# The most requests one answer may take when it keeps running out of tokens with no
# text, and the setting asked for on those repeats: a lower reasoning effort, a name
# every request settings file already knows (it is dropped, and remembered, for a
# server that refuses it).
LENGTH_RETRIES = 2
# Every repeat after a cut-off answer asks for four times the limit before it (see
# ``retry_limit``): 800, then 3,200, then 12,800 for the overview.
LESS_REASONING = ("reasoning_effort", "low")
# A 200 answer that carries an error is the model being unavailable for that
# request: it is asked once more after this many seconds.
ERROR_PAUSE = 2.0
FORMAT_REMINDER = (
    "\n\nReminder: give the answer itself, in exactly the format asked for above, "
    "and keep any thinking short."
)
GATEWAY_DOWN = (
    "Keeplane's gateway can't be reached right now. What was already written "
    "is kept; run the build again in a few minutes to carry on."
)
MODEL_DOWN = (
    "{model} is unavailable right now. What was already written is kept; run "
    "the build again in a few minutes, or choose another allowed model with "
    "--model."
)
TOO_BIG = (
    "{model} refused a request as too big for its context. Choose a model with a "
    "larger context with --model."
)
REFUSED = (
    "The gateway refused the request for {model}. Run `keeplane models` to see "
    "the models this project allows."
)
BAD_ANSWER = (
    "The model's answer wasn't in the expected shape, so nothing was written for it."
)
USED_LIMIT = (
    " The model used its whole output limit of {limit} tokens on reasoning and "
    "gave no text."
)
OVER_ALLOWANCE = (
    "Another request of up to {limit} output tokens would pass the {allowance} the "
    "build may ask for ({asked} already asked), so it stopped here to stay inside "
    "its reserve. What was already written is kept."
)


class NoText(ConnectionError):
    """A model that gave no text (or the allowance for asking again ran out).

    ``code`` is one of the fixed codes ``no_text``, ``no_text_limit`` or ``allowance``;
    a gateway that is down, a refused model or an over-big request are not this.
    """

    def __init__(self, message, code, facts=""):
        super().__init__(message)
        self.code = code
        self.facts = facts  # the fixed shape facts of the answer (see ``shape_facts``)


NO_TEXT_CODES = ("no_text", "no_text_limit", "allowance")


def retry_limit(first, ceiling):
    """The token limit for the retry of an answer that ran out of tokens.

    Four times the first limit, at most RETRY_CEILING, never above the developer's
    own limit for the model, never below the first limit.
    """
    sent = min((n for n in (first, ceiling) if n is not None), default=None)
    bigger = min(sent * RETRY_FACTOR, RETRY_CEILING) if sent else RETRY_CEILING
    if ceiling is not None:
        bigger = min(bigger, ceiling)
    return max(bigger, sent) if sent else bigger


def refusal_text(answer):
    """Why an answer without text is refused: plain words and a code, never its text."""
    text = BAD_ANSWER
    if answer.finish == "length" and answer.limit is not None and answer.reasoning:
        text += USED_LIMIT.format(limit=answer.limit)
    return text + shape_facts(
        answer.reason(), answer.finish, answer.reasoning, less_reasoning=answer.less
    )


def refusal(answer):
    """The refusal of an answer without text: ``NoText`` for the causes that are that."""
    code = answer.reason()
    if code in NO_TEXT_CODES:
        return NoText(
            refusal_text(answer),
            code,
            shape_facts(code, answer.finish, answer.reasoning, less_reasoning=answer.less),
        )
    return ConnectionError(refusal_text(answer))


def answer_text(message):
    """The text of a chat answer's message, or None when it has none.

    Only ``content`` counts (text, or a list of text parts); a reasoning field
    is never taken as the answer.
    """
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        parts = [
            part.get("text")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        content = "".join(parts)
    if not isinstance(content, str) or not content.strip():
        return None
    return content


class Answer:
    """One request's answer, read without keeping any of its text but the content."""

    def __init__(self, text, finish, reasoning, error, shaped, ceiling, limit=None):
        self.limit = limit  # the output limit this request was sent with
        # Whether the lower reasoning effort was "sent", "dropped" (this server refuses
        # it) or the developer's "own" setting was kept; None when none was asked for.
        self.less = None
        self.text = text
        self.finish = finish
        self.reasoning = reasoning
        self.error = error
        self.shaped = shaped  # a choice with a message object was there
        self.ceiling = ceiling

    def reason(self):
        """The fixed code for why this answer has no text."""
        if self.error:
            return "error_answer"
        if not self.shaped:
            return "no_message"
        return "no_text_limit" if self.finish == "length" else "no_text"


def shape_facts(reason, finish=None, reasoning=None, text_chars=None, less_reasoning=None):
    """``" (reason: ...)"``: a code from a fixed list and shape facts, never answer text."""
    facts = ["reason: " + reason]
    if finish is not None:
        facts.append(
            "finish=" + (finish if re.fullmatch(r"[a-z_]{1,20}", finish) else "other")
        )
    if reasoning is not None:
        facts.append("reasoning=" + ("yes" if reasoning else "no"))
    if text_chars is not None:
        facts.append("text_chars=%d" % text_chars)
    if less_reasoning in ("sent", "dropped", "own"):
        facts.append("less_reasoning=" + less_reasoning)
    return " (" + ", ".join(facts) + ")"


def read_answer(data, ceiling):
    """An ``Answer`` from a decoded chat answer."""
    choice = None
    try:
        choice = data["choices"][0]
    except (KeyError, IndexError, TypeError):
        pass
    if not isinstance(choice, dict):
        choice = {}
    message = choice.get("message")
    finish = choice.get("finish_reason")
    finish = finish if isinstance(finish, str) else None
    error = bool(
        (isinstance(data, dict) and data.get("error"))
        or choice.get("error")
        or finish == "error"
    )
    reasoning = isinstance(message, dict) and any(
        message.get(name) for name in ("reasoning", "reasoning_content", "reasoning_details")
    )
    return Answer(
        answer_text(message), finish, reasoning, error, isinstance(message, dict), ceiling
    )


class Gateway:
    """One signed-in way to ask the gateway's chat route; counts every answer's tokens."""

    def __init__(self, gateway, project_id, token, model, timeout=300, provider_kind=None):
        self.url = gateway_endpoint(gateway) + "/chat/completions"
        self.project_id = project_id
        self.token = token
        self.model = model
        self.timeout = timeout
        # ADR 035 section 9: one tally for the whole build; a request with no usage is
        # priced like the dearest request so far, and the provider's own charge is kept.
        self.provider_kind = provider_kind
        self.tally = usage_relay.Tally()
        self.counts = self.tally.counts
        self.pause, self.sleep = ERROR_PAUSE, time.sleep
        # The most output tokens all the requests of this Gateway may ask for together
        # (None: no allowance), and what has been asked for so far. It keeps a build
        # that retries inside its reserve: a request that would pass it is not sent.
        self.output_budget = None
        self.output_asked = 0
        # A ``usage_journal.Journal`` and a ``reporter(rows, numbers)`` that sends
        # them (``connected`` sets both): each request is written as sent and as
        # answered, and its usage is reported as soon as it returns, so a build that
        # stops later has already recorded what it spent. ``unsent`` holds the numbers
        # whose report the server has not accepted yet, and ``retry()`` sends those
        # reports again as they were.
        self.journal = None
        self.reporter = None
        self.unsent = set()
        self.retry = None
        self.warning = ""
        self.number = None

    def rows(self):
        """The build's counts per model, with the provider's own charge where known."""
        return self.tally.rows()

    def complete_once(self, system, user, max_tokens=None):
        """``complete`` without its own retry: exactly one request."""
        return self.complete(system, user, max_tokens, retry=False)

    def complete(self, system, user, max_tokens=None, retry=True):
        """The model's text for one system and one user message.

        At most one more request is made, whatever the cause, and every request is
        counted. No text because the token limit ran out (the model spent it
        thinking): asked again with four times the limit (see ``retry_limit``) and
        a format reminder. A 200 answer that carries an error: asked again, as it
        was, after a short pause; an error again is the model being unavailable. No
        text for any other reason: asked again with the reminder and the same
        limit. An answer still without text is refused, with the cause as a code.
        With ``retry`` false there is no second request, and the first answer's
        cause is the one refused with.
        """
        first = self.ask(system, user, max_tokens)
        if first.text is not None:
            return first.text
        if not retry:
            if first.error:
                raise ConnectionError(MODEL_DOWN.format(model=self.model))
            raise refusal(first)
        if first.error:
            self.sleep(self.pause)
            second = self.ask(system, user, max_tokens)
        else:
            limit, lessen = max_tokens, False
            if first.finish == "length":
                limit, lessen = retry_limit(max_tokens, first.ceiling), True
            second = self.ask(system, user + FORMAT_REMINDER, limit, lessen)
            # Still no text at the limit, and an allowance for the build to ask again:
            # one more request at four times that limit (it counts like any other).
            extra = LENGTH_RETRIES - 1 if self.output_budget is not None else 0
            while (
                extra > 0
                and second.text is None
                and not second.error
                and second.finish == "length"
            ):
                extra -= 1
                limit = retry_limit(limit, second.ceiling)
                second = self.ask(system, user + FORMAT_REMINDER, limit, True)
        if second.text is not None:
            return second.text
        if second.error:
            raise ConnectionError(MODEL_DOWN.format(model=self.model))
        raise refusal(second)

    def ask(self, system, user, max_tokens, lessen=False):
        """An ``Answer``: one request; its text is None when it has none.

        ``lessen`` asks for less reasoning (``LESS_REASONING``) unless the developer's
        own settings name a reasoning effort or this server refused it before.
        """
        body = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        # The developer's own settings for this model (Spec 004 ST26), as `code` sends them.
        try:
            body.update(request_settings.for_model(self.model))
        except settings_file.SettingsError as error:
            raise ConnectionError(str(error)) from None
        ceiling = body.get("max_tokens")
        if max_tokens is not None:
            # Explicit, so the cost of one answer is bounded; never above the developer's own.
            body["max_tokens"] = min(max_tokens, body.get("max_tokens", max_tokens))
        sent_limit = body.get("max_tokens")
        if self.output_budget is not None and sent_limit is not None:
            if self.output_asked + sent_limit > self.output_budget:
                raise NoText(
                    OVER_ALLOWANCE.format(
                        limit=sent_limit,
                        allowance=self.output_budget,
                        asked=self.output_asked,
                    ),
                    "allowance",
                    shape_facts("allowance"),
                )
            self.output_asked += sent_limit
        less, state = (), None
        if lessen and LESS_REASONING[0] in body:
            state = "own"
        elif lessen and usage_relay.was_refused((self.url, self.model), LESS_REASONING[0]):
            state = "dropped"
        elif lessen:
            body[LESS_REASONING[0]] = LESS_REASONING[1]
            less, state = (LESS_REASONING[0],), "sent"
        payload = json.dumps(body).encode("utf-8")
        # No ambient proxy or redirect can carry the credential elsewhere.
        opener = build_opener(ProxyHandler({}), NoRedirects())
        body, asked = payload, ()
        # The choice of which connections ask for the provider's charge: step P1 moves it
        # into the provider's description; until then it is every openai_compatible one.
        if self.provider_kind == "openai_compatible":
            body, asked = usage_relay.with_usage_request(payload, (self.url, self.model))
        asked = tuple(asked) + less
        raw = self.send(opener, body, asked)
        if len(raw) > ANSWER_LIMIT:
            self.count(self.number, None, counted=False, status=2)
            raise ConnectionError(BAD_ANSWER + shape_facts("too_big"))
        # Every answer's usage counts, a refused or badly shaped one too (ADR 035
        # section 9): the provider charged for it whatever Keeplane did with the text.
        reader = usage_relay.Reader(False)
        reader.feed(raw)
        self.count(self.number, reader.finish(), reader.reported, reader.charge, 2)
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            data = None
        answer = read_answer(data, ceiling)
        answer.limit = sent_limit
        if state == "sent" and usage_relay.was_refused((self.url, self.model), LESS_REASONING[0]):
            state = "dropped"  # the server refused it on this very request
        answer.less = state
        return answer

    def send(self, opener, body, asked):
        """One POST to the gateway: the answer's bytes, once more without a refused field."""
        self.number = self.journal.sent(self.model) if self.journal else None
        outgoing = Request(
            self.url,
            method="POST",
            data=body,
            headers={
                "Authorization": "Bearer " + self.token,
                "X-Keeplane-Project-ID": self.project_id,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with opener.open(outgoing, timeout=self.timeout) as answer:
                return answer.read(ANSWER_LIMIT + 1)
        except HTTPError as error:
            try:
                raw = error.read(4096).decode("utf-8", "replace")
            finally:
                error.close()
            if error.code >= 500:
                # Sent and answered with a server error: the model may have run.
                self.count(self.number, None, status=5)
            else:
                self.count(self.number, None, counted=False, status=error.code // 100)
            if asked and error.code == 400:
                # Any 400 to a request with fields we added is tried once more without
                # them; the server is remembered only if that succeeds. A request with
                # the lower reasoning effort loses that field first, alone.
                mentions = LESS_REASONING[0] in raw.lower()
                if LESS_REASONING[0] in asked and mentions:
                    gone = (LESS_REASONING[0],)
                else:
                    gone = tuple(n for n in asked if n != LESS_REASONING[0])
                if gone:
                    left = tuple(name for name in asked if name not in gone)
                    again = self.send(opener, usage_relay.without_fields(body, gone), left)
                    usage_relay.remember((self.url, self.model), gone)
                    return again
            raise self.refusal(error.code, raw.lower()) from None
        except (URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, TimeoutError):
                # Sent, and never answered: the model may have run, so it counts as a
                # request with no usage (a refused connection does not).
                self.count(self.number, None)
            else:
                self.count(self.number, None, counted=False)
            raise Unreachable(GATEWAY_DOWN) from None

    def count(self, number, found, reported=True, charge=None, status=0, counted=True):
        """Count one request, write it as answered and report it; never raises.

        A request that was refused or never answered (``counted`` false) is only
        written. A counted one is reported at once, on its own, as a report of its own:
        a request is in one report for ever, so one the server did not accept is sent
        again by ``finish`` as that same report, with the same ID.
        """
        added = None
        if counted:
            added = self.tally.record(self.model, found, reported, charge)
        if self.journal is not None and number is not None:
            self.journal.answered(number, counted, found, reported, charge, status)
        if added is not None and self.reporter is not None and number is not None:
            warning, accepted = self.reporter({self.model: added}, {self.model: [number]})
            if not accepted:
                self.unsent.add(number)
            self.warning = warning or self.warning

    def settle(self):
        """Count each request sent and never answered (the build was interrupted).

        Each is one request with no usage, in a report of its own with its own ID.
        """
        if self.journal is None:
            return
        with self.journal.lock:
            waiting = sorted(self.journal.waiting)
        for number in waiting:
            self.count(number, None)

    def finish(self):
        """Send again the reports the server hasn't accepted; a warning line or ""."""
        self.settle()
        pending = self.journal.pending() if self.journal is not None else []
        if (self.unsent or pending) and self.retry is not None:
            warning, accepted = self.retry()
            if accepted:
                self.unsent.clear()
            else:
                self.warning = warning
                for _, batch in pending:
                    self.unsent.update(batch["numbers"])
                self.unsent.add(0)
        return self.warning if self.unsent else ""

    def clean(self):
        """True when nothing is left for a later recovery: the journal may be removed."""
        return not self.unsent and (self.journal is None or self.journal.settled())

    def refusal(self, status, text):
        if status == 401:
            return SignInExpired()
        if any(sign in text for sign in coding.CONTEXT_SIGNS):
            return ConnectionError(TOO_BIG.format(model=self.model), status)
        if status == 429 or status >= 500:
            return ConnectionError(MODEL_DOWN.format(model=self.model), status)
        return ConnectionError(REFUSED.format(model=self.model), status)


@contextmanager
def connected(profile_path, project_id, name, model, gateway, directory, notify):
    """Sign in checks as `keeplane code` makes them; yield a Gateway and its report.

    The yielded ``report()`` sends the usage counted so far and returns a warning
    line ("" when none), like a coding turn's (ADR 029).
    """
    project = project_identity.resolve(directory, project_id, name)
    if gateway is not None:
        gateway = gateway_endpoint(gateway)
    with opened(profile_path) as profile:
        credential = profile.load()
        if gateway is None:
            saved = getattr(credential, "gateway", None)
            if not saved:
                raise ConnectionError(coding.NO_GATEWAY)
            gateway = gateway_endpoint(saved)
        secrets = (credential.access_token, credential.refresh_token)

        def say(message):
            for secret in secrets:
                message = message.replace(secret, "[redacted]")
            notify(message)

        actor = account(credential.issuer, credential.access_token)
        if actor["id"] != credential.actor_id:
            raise ProfileError("The server account changed; sign in again.")
        # Usage an earlier build or turn sent and did not report (it was stopped).
        usage_journal.recover(profile_path, credential)
        register(credential.issuer, project.id, project.name, credential.access_token)
        catalog = models(credential.issuer, project.id, credential.access_token)
        if not catalog["models"]:
            raise ConnectionError(coding.NO_MODELS)
        allowed = {row["id"] for row in catalog["models"]}
        if model is None:
            model = coding.routed_model(
                credential.issuer, project.id, credential.access_token, allowed, say
            )
        else:
            if model not in allowed:
                raise ConnectionError(coding.NOT_ALLOWED)
            model = coding.chosen_model(
                credential.issuer, project.id, model, credential.access_token, say
            )
        if model not in allowed:
            raise ConnectionError(coding.NOT_ALLOWED)
        try:
            kind = server_connection.prompt_caching_answer(
                credential.issuer, project.id, model, credential.access_token
            )[1]
        except ConnectionError:
            kind = None
        client = Gateway(gateway, project.id, credential.access_token, model,
                         provider_kind=kind)

        # Every request is written to a journal as it is sent and answered and reported
        # as it returns (ADR 029); a build that stops part way has recorded its spend,
        # and one that is killed is reported by the next signed-in command.
        journal = usage_journal.Journal.start(
            profile_path, credential.issuer, project.id, credential.actor_id
        )
        client.journal = journal

        def send(rows, numbers):
            return usage_journal.report(
                journal, credential.issuer, project.id, credential.access_token,
                rows, numbers,
            )

        client.reporter = send
        client.retry = lambda: usage_journal.send_pending(
            journal, credential.issuer, credential.access_token
        )

        def report():
            warning = client.finish()
            journal.close(remove=client.clean())
            return warning

        try:
            yield client, report
        finally:
            client.settle()
            journal.close()
