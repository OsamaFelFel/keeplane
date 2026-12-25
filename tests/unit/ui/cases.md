# React UI unit cases

Run `npm run test:unit` from `components/admin-ui/`. Vitest discovers test
files in this top-level `tests/unit/ui/` directory; component source has no
colocated tests.

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| UI-01 | Open Create user, enter a too-short username and password, then submit. | Developer is selected by default, validation explains both inputs, and no request reaches the account API. |
| UI-02 | Create an Admin. | One protected request carries the chosen role and an operation ID; the dialog reports the new user. |
| UI-03 | Create a user when Keeplane doesn't answer, then choose Check, which finds it. | Nothing changes before 10 seconds; at 10 seconds the dialog says it isn't clear whether the user was created, that Keeplane didn't answer in time, and offers Check and Cancel; Check closes it with the user. The write is not repeated. |
| UI-04 | Lose the answer, choose Check, which finds nothing, then send again. | The dialog says Keeplane didn't answer in time. After Check the form shows what was typed, including the role, and the second request reuses the operation ID. |
| UI-05 | Create user gets a 500, 502, 503 or 504. | The dialog says it isn't clear whether the user was created and "Keeplane couldn't confirm the result. Check to find out.", and offers Check instead of saying nothing was saved. |
| UI-06 | Create user gets a success answer that names no user. | The dialog says Keeplane couldn't confirm the result, offers Check and reports no user. |
| UI-07 | Keeplane refuses the user, for example a taken name, then the admin edits the username. | The dialog says "[Username] wasn't created" with the username Keeplane refused, keeps what was typed and offers no Check. The title keeps naming the refused username while the field changes. |
| UI-08 | Keeplane refuses a 64-character username, the longest allowed. | The title names the whole username, not shortened, and may break inside it to wrap within the dialog, as table text wraps in the design system. |
| UI-09 | Keeplane refuses the user, or answers with a server error. | "[Username] wasn't created" and "It isn't clear whether [Username] was created" each show a circle-alert icon and a weight-600 title, as in `Users-create-failed.dc.html` and `Users-create-no-answer.dc.html`. |
| UI-10 | Lose the answer, then choose Check, which also gets no answer. | Check is off while it runs. The dialog stays in No answer: "It isn't clear whether [Username] was created" and "Keeplane didn't answer in time. Check again.", with the fields off and Cancel and Check. |
| UI-11 | Create a user and hold the answer, as in `Users-create-saving.dc.html`. | Create user is marked busy (`aria-busy`) and shows a spinner; the dialog itself is not marked busy, so the status can be announced; a status only screen readers hear is in the dialog and empty before saving, and says "Saving" once saving starts (screen readers announce a change to a status already on the page, not one that arrives holding its text); the username, password, roles and both buttons are off, no result message or Check shows and Escape doesn't close the dialog; when the answer comes, the dialog closes with the new user and the request was sent once. |
| UI-ROLE-01 | Change a Developer to Admin while Keeplane refuses it, for example "Account not found". | The dialog stays open with Admin still chosen and shows the design system's failure message: a circle-alert icon, "[Username]'s role wasn't changed" at weight 600, then the reason as a sentence and "Nothing was saved. Check the details and try again." It offers no Check; Change role stays available. The change is sent once. |
| UI-ROLE-02 | Change a role while Keeplane answers with a 500 or 503, answers without naming the user, or the connection drops. | The same failure message says "It isn't clear whether [Username]'s role was changed", then "Keeplane couldn't confirm the result. Check to find out." (an answer that doesn't confirm) or "Keeplane didn't answer in time. Check to find out." (no answer); it doesn't say nothing was saved. The roles stay off and the buttons are Cancel and Check. |
| UI-ROLE-03 | Open Change role. | The title is "Change role", the role group's legend reads "Role for [Username]" with the real username in `ink` at the legend's own weight (only bracketed placeholders are `ink-muted`), and the button reads "Change role", as in `Users-role.dc.html`. It is off until another role is chosen. |
| UI-ROLE-04 | Change a role and hold the answer. | The status only screen readers hear is in the dialog and empty before saving. The button shows a spinner, the status says "Saving", the roles and both buttons are off and Escape doesn't close the dialog; when the answer comes, the dialog closes with the new role. |
| UI-ROLE-05 | Change a role when Keeplane doesn't answer, then choose Check, which reads back the new role. | Nothing changes before 10 seconds; at 10 seconds the dialog says it isn't clear whether the role was changed and that Keeplane didn't answer in time, offers Check and the Saving status is empty again. Check looks up the user and closes the dialog with the new role. The change is not sent again. |
| UI-ROLE-06 | Lose the answer, choose Check, which reads back the old role, then send again. | The form comes back with the chosen role and no message; sending again sends the same role, so the role is changed once. |
| UI-ROLE-07 | Check when other users' names contain the username and fill the first page of matches; then Check when the user isn't found. | Check pages through the matches until it finds the user by ID and closes with the new role; a user that isn't found brings the form back, and sending again shows "[Username]'s role wasn't changed" with "Account not found. Nothing was saved. Check the details and try again." |
| UI-ROLE-08 | Check gets no answer. | Check is off while it runs. The dialog stays in No answer: "It isn't clear whether [Username]'s role was changed" and "Keeplane didn't answer in time. Check again.", with the roles off and Cancel and Check, as in Create user (UI-10). |
| UI-ROLE-09 | Choose Cancel after no answer. | The dialog closes without reporting a change. |
| UI-SIGN-01 | Open sign-in while no single sign-on provider is connected. | Only username, password and Sign in appear, with "No account? Ask your admin."; there is no single sign-on or sign-up control. |
| UI-SIGN-02 | Open sign-in while the server reports a connected provider. | Sign in with single sign-on also appears, and the note reads "No account? Signing in with single sign-on creates one. For a username and password, ask your admin." |
| UI-SIGN-03 | Open sign-in. | The Keeplane mark and name come first, then the title "Sign in". |
| UI-SIGN-04 | Sign in with a wrong password. | "The username or password is wrong." shows as a failure message with a circle-alert icon and a weight-600 line. |
| UI-USERS-01 | Open Users with the break-glass admin and a local user. | The break-glass row says it is managed at infrastructure level and has no action; other rows have Change role; there is no edit or remove action. |
| UI-USERS-02 | Choose Next, then search. | Next asks for page 2; search asks the server for matches from page 1, 25 at a time. |
| UI-USERS-03 | Change a role from Users. | Users shows the change, and focus goes back to that row's Change role after the table reloads. |
| UI-USERS-04 | Create a user from Users when Keeplane saves it but the answer is lost, then choose Check, which finds it. | The dialog closes, Users shows the new user with the chosen role, and the user was sent once. |
| UI-USERS-05 | Open Change role from a row, choose Cancel, open it again with the keyboard, then press Escape. | The dialog opens with focus on the role the user has now. Each time it closes, focus goes back to that row's Change role, as Dialog states asks, and no change is sent. |
| UI-CSRF-01 | Submit a browser change. | A fresh masked token is sent with same-origin credentials and the original JSON headers. |
| UI-CSRF-02 | Fail token bootstrap. | No mutation request is sent. |
| UI-CSRF-03 | Refuse or disconnect a mutation. | The write is not repeated automatically. |
| UI-CSRF-04 | Supply a different-origin URL. | No token or request is sent to that origin. |
| MOD-UI-01 | Open Models with zero, one and two personal-key registrations. | Each personal row shows its server count below “Each developer's own”; shared models show no count. |
| MOD-UI-02 | Add a cloud model that Keeplane refuses, for example “OpenAI refused the key (status 401). Nothing was saved.” | The dialog stays open with the model and key entered and shows the design system's failure message “[Model] wasn't added” with the reason and “Check the details and try again.”, as in `Model-add-failed.dc.html`. |
| MOD-UI-03 | Add a model the provider already has (409 “coder from OpenAI is already added.”). | The Model field is marked invalid and shows that line under it, as in `Model-add-duplicate.dc.html`; there is no “wasn't added” message and the add is sent once. |
| MOD-UI-04 | Open Models while the models are still loading. | The Models table shows “Loading models…” in place of its rows, with no Edit or Set up. |
| MOD-UI-05 | Open Models while the gateway isn't answering, then choose Try again once it answers; and lose the gateway after the models were listed. | The notice reads “The model gateway isn't answering.” and “Developers' tasks can't reach any model, and models can't be added or changed, until it answers again.”; Add model and every Edit are off; Try again reads the models once more and the notice goes when they load. |
| MOD-UI-06 | Open Models with the gateway up, then down. | The page names no gateway product (such as agentgateway or LiteLLM) and no version. |
| MOD-UI-07 | Add a model when the gateway refuses it (503 “The gateway didn't register it. Nothing was saved.”). | The dialog stays open and shows “[Model] wasn't added” with “The gateway didn't register it. Nothing was saved. Check the details and try again.” |
| MOD-UI-08 | Add a local runner's model that doesn't answer through the gateway (503 “The model didn't answer through the gateway. Nothing was saved.”); then when its gateway entry may remain. | The dialog stays open and shows “[Model] wasn't added” with “The model didn't answer through the gateway. Nothing was saved. Check the details and try again.” When the entry may remain (“The model didn't answer through the gateway. The model may remain in the gateway without Keeplane approval. Check Models.”), and for a cloud model whose entry may remain after “The gateway didn't register it.” or “OpenAI refused the key (status 401).”, it shows the message as given, ending “Check Models.”, without “Nothing was saved” or “try again”. |
| MOD-UI-09 | Add a cloud model and a local runner's model while Keeplane can't save the approval (503 “Keeplane couldn't save the model approval. Nothing was saved.”); then when its gateway entry may remain (503 “Keeplane couldn't save the model approval. The model may remain in the gateway without Keeplane approval. Check Models.”). | The dialog shows “[Model] wasn't added” with “Keeplane couldn't save the model approval. Nothing was saved. Check the details and try again.”; when the entry may remain, it shows that reason as given, without “Nothing was saved” or “try again”. |
| MOD-UI-10 | Edit a shared-key model, enter a replacement key and save while the previous key can't be restored (503 “The replacement key didn't answer through the gateway. A verification model may need cleanup. Check Models.”, “The replacement key didn't work. The model may need admin attention. Check Models.” or “Keeplane couldn't save the change. The model may need admin attention. Check Models.”). | The Edit dialog stays open and shows the message exactly as given, with nothing added. |
| MOD-UI-11 | Open Edit for a shared-key, a no-key cloud, a no-key local and an own-key model on Keeplane's gateway, then an own-key and a no-key model on a customer-run gateway. | Edit shows the three choices of `Model-edit.dc.html` with the current one checked. Only choices Edit can save can be picked: the current one; developers' own keys for a no-key cloud model; No key for an own-key model on a customer-run gateway. A shared key is never offered to a model without one (Edit has no step to enter a key). |
| MOD-UI-12 | On a customer-run gateway, add a class to an own-key model and save (422 “Keeplane can't pass developers' own keys to a gateway it doesn't run yet, so use No key for this model. Nothing was saved.”), then choose No key needed and save. | The refusal shows with “Check the details and try again.” and no other button; the second save sends `key_choice: none` with the new classes and closes with “Saved coder.” |
| MOD-UI-13 | Move a no-key cloud model to developers' own keys. | The CLI note and “Keeplane checks that the provider answers” appear; the save sends `key_choice: personal`. |
| MOD-UI-14 | Open Edit for a shared-key cloud model, an own-key model on a customer-run gateway and a no-key local model. | With a choice greyed out, the Provider key group shows “To use a choice that's greyed out, remove the model and add it again with that key choice.” and that line is the group's description (`aria-describedby`), so screen readers read it. |
| MOD-UI-15 | Open Models when the listing says `admin_interface_not_limited`, then when it does not. | A lasting alert says “The gateway's admin interface is not limited yet: finish the upgrade”, naming no gateway product; without the flag it is not there. |
| CL-UI-01 | Open Models with two levels on Keeplane's pick and one changed by an admin. | The Complexity table marks each model “Keeplane's pick” or “changed by an admin”. |
| CL-UI-02 | Change Simple to another model. | The dialog offers only set-up models, names Keeplane's pick, disables Use Keeplane's pick for a level on Keeplane's pick, sends one protected request and shows the change. |
| CL-UI-03 | Choose Use Keeplane's pick on an admin-changed level. | The request sends no model and the page says the level uses Keeplane's pick again. |
| CL-UI-04 | The server refuses a level change. | The dialog stays open with the reason. |
| CL-UI-05 | Choose Remove model for a model an admin-changed level uses. | “[model] is still in use” lists “Complexity level: Complex”; no removal request is sent. |
| CL-UI-06 | A level was changed to a model after the page loaded, then the admin removes it. | The server's 409 opens the same in-use dialog with the level it names. |
| CL-UI-07 | No model is set up. | Each level says “No model set up yet” and Change is disabled. |
| CL-UI-08 | An admin's model isn't set up now. | The row explains that the admin's model isn't set up. |
| PR-UI-01 | Open Models with a rule for the Architect. | The Persona rules table shows “Persona is Architect” and its model. |
| PR-UI-02 | Add a rule for Frontend. | The dialog offers Architect, Developer and Frontend and only set-up models, keeps Add rule disabled until a model is chosen, sends one protected request and shows the new rule with a notice. |
| PR-UI-03 | Open Add rule with Architect, which already has a rule, then choose Developer. | The dialog says the new rule replaces Architect's current model; the note goes away for Developer. |
| PR-UI-04 | The server refuses the rule. | The dialog stays open with the reason. |
| PR-UI-05 | Remove a model the Architect rule uses. | The in-use dialog lists “Persona rule: Architect” and no level; no removal request is sent. |
| PR-UI-06 | A rule was added after the page loaded, then Remove model is confirmed. | The server's 409 opens the in-use dialog with “Persona rule: Frontend”. |
| PR-UI-07 | No rules; a rule whose model isn't set up; no set-up model. | “No persona rules yet”; the row says the rule sends no work; Add rule is disabled. |
| PR-UI-08 | Remove a model and the server accepts. | The request is DELETE with a JSON content type, the action header and `{}`; the page says it was removed. |

## Projects

- Admins can see project names, onboarding state and who used each project.
- Class columns disappear while classes are off.
- Search returns to the first bounded page; Previous and Next follow server results.
- Empty and unavailable states are clear. Failed reloads do not leave stale rows visible.
- Set class submits the explicit choice through the protected action, including React StrictMode.
- A refused write keeps the choice. A lost reply or ten-second timeout offers Check without repeating the write.
- Readback confirms the saved class. If classes were turned off, the dialog keeps the result uncertain rather than clearing an assignment.
- Set class has a status only screen readers hear, in the dialog and empty before saving. It says "Saving" while saving and "Checking" while Check reads back, and is empty again once the result shows, so screen readers announce each change.

## Data classes (`DataClassesPage.test.tsx`)

Spec 005 ST18. The fake server keeps class rows and answers like the data-class
API; the 1280px and 320px looks are in the
[browser cases](../../browser/data-classes-cases.md) (DC-UI-01 to DC-UI-03).

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| DC-UI-11 | Choose Add class, enter Restricted, tick `coder` and add it. | Only models set up in Keeplane are offered and none is ticked to begin with. One protected request carries the name and `coder`; the page says "Added Restricted." and the table lists Restricted with `coder`. |
| DC-UI-12 | Edit Confidential: rename it Secret, untick `coder`, tick `reviewer` and save. | The dialog starts with `coder` ticked. One protected request carries the new name and `reviewer`; the page says "Saved Secret." and the table shows Secret with `reviewer` and no Confidential row. |
| DC-UI-13 | Edit Confidential, which a project uses, choose Remove class and confirm. | Keeplane refuses it: the confirmation shows "Projects still use this class". After Cancel, Confidential is still listed with its one project and no removal notice. |

## Personal data in requests (`DataClassesDetection.test.tsx`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| DC-UI-05 | Open Data classes with classes on and detection never changed. | The Personal data in requests section shows the switch off and Confidential under Handle it as. |
| DC-UI-06 | Turn detection on, then choose Internal. | Each change sends one protected request with the switch and class, and a notice confirms it. |
| DC-UI-07 | Open Data classes with classes off. | The detection section is hidden. |
| DC-UI-08 | Open Data classes when the detector isn't installed or the install doesn't send messages. | The switch is disabled and the page says "Personal-data detection isn't installed. Install it, then turn this on." |
| DC-UI-09 | The detector disappears after detection was turned on. | The switch can still be turned off. |
| DC-UI-10 | Open Data classes with classes on, then with classes off. | With classes on, the page ends with "When Audit records settings changes and held-back requests, every change here and every request detection holds back is recorded." With classes off, that line is hidden with the rest of the class settings. |

The sign-in card title's size, `page-title` 28px on 36px at 600, is checked in a real browser by BR-13 in `tests/browser/users-cases.md`; the rest of the card's look and the failure message's look by BR-15 and BR-16.

## Audit (`AuditPage.test.tsx`)

Spec 006 ST21. The fake server answers like the Audit API with every optional
kind off; the 1280px and 320px looks are in the
[browser cases](../../browser/audit-cases.md) (AU-UI-03).

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| UI-AUD-01 | Open Audit. | Each record switch reads as `Audit.dc.html` shows it: "Changes to models, routing and data classes" ("Who changed what, and when."), "Requests held back by personal-data detection" ("A reference to the request, whose it was, its project, the class it was handled as and why. The prompt is never stored."), "Which model each request was sent to" ("The model, the developer and the project, when a request is sent. No prompt or answer text.") and "Sign-ins with the break-glass admin" ("When someone signed in with it."). There are no other switches. |
| UI-AUD-02 | Read the What is recorded section. | Nothing says a model answered or names a task: a Model answers record is written when the request is sent, so a request that later fails still has one (governance issue #36). |

## Editions

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| EDN-UI-01 | Open Editions with no server extension installed. | There is no Installed extensions card. |
| EDN-UI-02 | Open Editions with one server app installed. | The card lists the app's label and its path under `/api/ext/`. |
| EDN-UI-03 | Open Editions when the extension list cannot be read. | The card is hidden, nothing says there was an error, and the rest of the page works. |
| CONN-UI-01 | Open Models with two provider connections. | Each shows its name, kind, address, whether it has a key, and the models using it; no key is shown. |
| CONN-UI-02 | Open Models with a connection a model uses. | Its Remove is off and the row says how many models use it and which; a connection no model uses can be removed. |
| CONN-UI-03 | Add a connection with a key. | The key is typed in a password field, sent once with the name, kind and address, and appears nowhere on the page afterwards. |
| CONN-UI-04 | Add a connection that Keeplane refuses. | The dialog stays open with the reason, the key field is empty and the key is not shown. |
| CONN-UI-05 | Change the address of a connection that has a key. | The dialog says the key must be entered again; the address and the key are sent together. |
| CONN-UI-06 | Change the address of a connection with no key. | No key field is offered. |
| CONN-UI-07 | Add a key to a connection no model uses. | The dialog asks for a provider model name to test the key on and sends it with the key. |
| CONN-UI-08 | Add a model on a connection with rates. | The request carries the Keeplane model id, the provider's model name, the connection and the rates with their date and source. |
| WEB-UI-01 | Open Web access with an empty list. | The table says web access is off and a note says an empty list means off. |
| WEB-UI-02 | Type a `*.` host. | The internal mark is off, with the reason, and the entry is sent as not internal. |
| WEB-UI-03 | Approve an exact host with a path prefix and the internal mark. | The host, prefix and mark are sent as typed. |
| WEB-UI-04 | Remove a destination. | A dialog asks first (and says when it is the last one); then the entry is deleted, sent as JSON with the action header and `{}`. |
| WEB-UI-05 | Open the log and filter by since, project and user. | Each row shows its time, user, project, address, allowed, reason, status and bytes; the filters go to the server as query values and the count and page show. |
| WEB-UI-06 | Choose Next in the log. | The server is asked for page 2. |
| WEB-UI-07 | Edit a data class. | Web access is on by default; turning it off sends `web_access: false` with the other settings. |
| CONN-UI-09 | Change the address of a keyed connection no model uses. | The dialog also asks for a model to test the key on and sends it as `test_model`. |
| CONN-UI-10 | Open Models when the connections list fails to load. | The section says the connections could not load and does not say "No connections yet". |
| CONN-UI-11 | Remove a connection and the server answers 503. | The reason is shown and the list is read again. |
| CONN-UI-12 | Remove a connection and the server accepts. | The request is DELETE with a JSON content type, the action header and `{}`; the page says it was removed. |
| COST-UI-01 | Open Cost. | The heading and intro are as `Cost.dc.html`; Show offers This month, Last month and Today, This month first. |
| COST-UI-02 | Read a row in each state: answers, partly confirmed, differs, report, estimate only. | Estimate, Confirmed, Difference and the status words are those of the canvas, with the report's date in words. |
| COST-UI-03 | Look at the status column. | Each status has its own mark (filled, half, triangle, outline); no row offers Why. |
| COST-UI-04 | Read a model with no price, a partial estimate, a row with no Keeplane model and a negative difference. | "no list price"; the partial-cost note; the provider's model name; "less" instead of "more". |
| COST-UI-05 | Read the footer. | It names the price list date and says totals only. |
| COST-UI-06 | The answer carries a per-developer field. | Nothing of it appears. |
| COST-UI-07 | Choose Last month, then Today. | `/api/cost` is asked for `last_month`, then `today`. |
| COST-UI-08 | Read how each connection is confirmed. | Answers, uploaded reports (with the days they cover) and nothing yet, each as the canvas words; no report-key wording. |
| COST-UI-09 | Open Cost while loading, with no rows, and when the answer fails. | "Loading…", "No records found." and "No connections yet", and "Cost could not load." with the reason. |
| COST-UI-10 | Open the menu. | Cost follows Models and routing and links to `/app/cost`. |
| COST-UI-11 | Upload a file for a connection. | The file's text is sent with the connection; the dialog closes and Cost is read again. |
| COST-UI-12 | Upload a file the server refuses (400). | "The report wasn't read", the reason and "Nothing was saved. Check the details and try again." in the open dialog; Cost is not read again. |
| COST-UI-13 | Choose a file over 60 KiB. | The same alert with "The file is too large; upload fewer days"; nothing is sent. |
| COST-UI-14 | The server answers 413. | Its message is shown in the same alert. |
| COST-UI-15 | Choose Cancel. | The dialog closes and nothing is sent. |
| COST-UI-16 | Compare the screen's fake answers with the field list the server test also checks. | The names are the same, so the screen and the server cannot drift apart silently. |
| COST-UI-17 | Read a report row that matches no model. | The provider's model name and "$0.00". |
| COST-UI-18 | Show money from the decimal string. | Cents from $1 with thousands separators, otherwise to the millionth and at least two decimals; halves round up (0.00000050 is $0.000001, 0.12345650 is $0.123457); no float is used. |
| COST-UI-19 | Read a differing row with only some requests confirmed. | "([k] of [n] requests)" follows Confirmed whatever the status. |
| COST-UI-20 | A connection name holds markup. | It is shown as text. |
| COST-UI-21 | Upload a file of 61 441 bytes, then one of 61 440. | The first is refused in the browser; the second is sent. |
| COST-UI-22 | Upload a file that is not UTF-8. | Nothing is sent; "The report wasn't read" with "The file is not a CSV Keeplane can read". |
| COST-UI-23 | Open the dialog for an OpenAI, an Anthropic and an OpenAI-compatible connection. | The hint names OpenAI, Anthropic and the connection's own name. |
| COST-UI-24 | Compare the statuses and ways of being confirmed the page maps. | They are the ones the server sends. |
| COST-UI-25 | The answer has no price list date. | The price-list sentence is left out; the rest of the footer stays. |
| COST-UI-26 | Format a missing, null, numeric, empty, "abc", "1e-7" or signed amount. | It is not a figure; nothing is shown from it. |
| COST-UI-27 | The answer has such a value in Estimate, Confirmed or Difference. | "no list price", "Not confirmed" or "Not known" is shown, never the raw value, and the page stays. |
| COST-UI-28 | A negative difference. | "$2.50 less". An amount of $0.995 reads "$0.995", as in the command line. |
| CL-UI-01 | Save a model's setup when the answer says a gateway copy has not shown it. | A dialog headed "[Model] was saved, not yet confirmed" names the copy; the page does not also say it was saved. Close dismisses it. |
| CL-UI-02 | Replace a connection's key and get the same kind of answer. | The same dialog shows; the page does not say the key was saved. |
| CL-UI-03 | Remove a model a copy still has. | The removal dialog shows the reason, which names the copy. |
| GCV-UI-01 | Open Gateway copies with copies in three states, a change shown everywhere and a model never enrolled. | Each copy shows its state in words, what is missing and what to do; the shown change and the model never enrolled are named. |
| GCV-UI-02 | Open Models where the models answer does not offer the view. | No Gateway copies section, and the view is never read. |
| GL-UI-01 | The gateway connection of an encrypted link with port 3000 open. | Encrypted, the port open, how each copy calls, both expiry dates, no warning. |
| GL-UI-02 | A certificate near its end, an expired authority, and a link the installer left off. | Days left and what to do; the reason it is off. |
| GL-UI-03 | The models page of a gateway you run. | Says it does not apply; the connection is not read. |
| GL-UI-04 | A link that was never turned on. | Says TLS is not turned on and names the Docker preview step, the chart values and the guide. |
| GL-UI-05 | One copy calls over TLS and one cannot be read. | Says not every copy shows how it calls. |
| GL-UI-06 | Check connection is used. | A fresh answer is asked for; the time it was read is shown. |
| GL-UI-07 | A gateway left on TLS while the app has no listener. | An alert with the repair. |
| GL-UI-08 | The page loads while a first read is running. | Asks again by itself and shows the answer. |
| GL-UI-09 | Port 3000 is closed, then does not answer the check. | Says closed, then not known. |
| GL-UI-10 | The answer gives a reason why request records are off, then none. | The server's sentence is shown as it is; without one there is no line about records. |
