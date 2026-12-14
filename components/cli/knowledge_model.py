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
from contextlib import contextmanager
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

if __package__:
    from . import (
        coding,
        project_identity,
        request_settings,
        settings_file,
        usage,
        server_connection,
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
    import usage
    import server_connection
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
# thinking and send no text. The one retry asks for twice the budget
# (never above the developer's own limit, and at most RETRY_CEILING) and repeats
# the format in a short reminder.
RETRY_FACTOR = 2
RETRY_CEILING = 8000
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


def finish_reason(data):
    """The first choice's ``finish_reason``, or None."""
    try:
        reason = data["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError, AttributeError):
        return None
    return reason if isinstance(reason, str) else None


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

    def rows(self):
        """The build's counts per model, with the provider's own charge where known."""
        return self.tally.rows()

    def complete(self, system, user, max_tokens=None):
        """The model's text for one system and one user message.

        When the answer has no text because the token budget ran out (the model
        spent it thinking), one retry asks with a larger budget and a format
        reminder. Both requests are counted. Any other answer without text, and
        a retry that again has none, is refused.
        """
        data, text, ceiling = self.ask(system, user, max_tokens)
        if text is None and finish_reason(data) == "length":
            bigger = min(
                (max_tokens or 0) * RETRY_FACTOR or RETRY_CEILING, RETRY_CEILING
            )
            if ceiling is not None:
                bigger = min(bigger, ceiling)
            sent = min((n for n in (max_tokens, ceiling) if n is not None), default=None)
            # Never lower than the first request's limit (the 8000 cap included).
            if sent is not None:
                bigger = max(bigger, sent)
            if sent is None or bigger > sent:
                data, text, _ = self.ask(system, user + FORMAT_REMINDER, bigger)
        if text is None:
            raise ConnectionError(BAD_ANSWER)
        return text

    def ask(self, system, user, max_tokens):
        """``(data, text, ceiling)``: one request; text is None when it has none.

        ``ceiling`` is the developer's own max_tokens for this model, or None.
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
        payload = json.dumps(body).encode("utf-8")
        # No ambient proxy or redirect can carry the credential elsewhere.
        opener = build_opener(ProxyHandler({}), NoRedirects())
        body, asked = payload, ()
        if self.provider_kind == "openai_compatible":
            body, asked = usage_relay.with_usage_request(payload, (self.url, self.model))
        raw = self.send(opener, body, asked)
        if len(raw) > ANSWER_LIMIT:
            raise ConnectionError(BAD_ANSWER)
        # Every answer's usage counts, a refused or badly shaped one too (ADR 035
        # section 9): the provider charged for it whatever Keeplane did with the text.
        reader = usage_relay.Reader(False)
        reader.feed(raw)
        self.tally.record(self.model, reader.finish(), reader.reported, reader.charge)
        try:
            data = json.loads(raw)
            message = data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            raise ConnectionError(BAD_ANSWER) from None
        return data, answer_text(message), ceiling

    def send(self, opener, body, asked):
        """One POST to the gateway: the answer's bytes, once more without a refused field."""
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
                self.tally.record(self.model, None)
            if asked and error.code == 400:
                # Any 400 to a request with fields we added is tried once more without
                # them; the server is remembered only if that succeeds.
                again = self.send(opener, usage_relay.without_fields(body, asked), ())
                usage_relay.remember((self.url, self.model), asked)
                return again
            raise self.refusal(error.code, raw.lower()) from None
        except (URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, TimeoutError):
                # Sent, and never answered: the model may have run, so it counts as a
                # request with no usage (a refused connection does not).
                self.tally.record(self.model, None)
            raise Unreachable(GATEWAY_DOWN) from None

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

        def report():
            return usage.report_turn(
                credential.issuer, project.id, credential.access_token, client.rows()
            )

        yield client, report
