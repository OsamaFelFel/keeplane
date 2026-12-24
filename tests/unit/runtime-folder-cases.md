# The local install's credential folder: cases

Automated in `test_runtime_folder.py`.

| ID | Case | Expected |
| --- | --- | --- |
| RF-01 | The folder is missing | It is made `0700`, missing parents `0755`, whatever the umask |
| RF-02 | A read-only use of a missing folder | Refused; nothing made |
| RF-03 | The folder is a symbolic link | Refused; the target keeps its mode |
| RF-04 | A file or a dangling link in its place | Refused; nothing changed or made |
| RF-05 | The folder, or one above it, belongs to another user | Refused; no mode changed |
| RF-06 | The user's own folder is readable by others | Reported with the command; the start closes it to `0700` and says so |
| RF-07 | The folder is writable by group or others | The start stops; mode unchanged |
| RF-08 | A folder above is writable by others | Refused without the sticky bit, accepted with it |
| RF-09 | A folder above is writable by a group | Accepted only for the user's own private group |
| RF-10 | A link above the folder | Followed; what it names is checked the same way |
| RF-11 | Secret files | `0600`, rewritten in place, never through a link |
| RF-12 | The script form used by `kind-up.sh` | Makes the folder, or exits 1 with the reason |
| RF-13 | `ask.py` with an open folder | Stops before reading the password |
| RF-14 | `up.py` | Checks the folder before anything in it is used |
