"""The request the kind cases send to a gateway from a pod, and its answer.

The probe runs as ``python -c PROBE url path body method`` with the key on its
standard input. A failed call answers with the exception type, the HTTP code
and the reason type only, never a message, a body or a key.
"""

import json


PROBE = """import json,sys,urllib.request
try:
 url,path,body,method=sys.argv[1:]
 key=sys.stdin.readline().strip()
 data=None if body=="null" else body.encode()
 request=urllib.request.Request(url+path,data=data,method=method or None,
  headers={"Content-Type":"application/json","Authorization":"Bearer "+key})
 with urllib.request.urlopen(request,timeout=10) as response:
  print(json.dumps({"status":response.status,"body":json.load(response)}))
except Exception as error:
 code=getattr(error,"code",None)
 reason=getattr(error,"reason",None)
 print(json.dumps({"failed":{"error":type(error).__name__,
  "code":code if isinstance(code,int) else None,
  "reason":None if reason is None else type(reason).__name__}}))
"""


def read_answer(stdout):
    """The probe's status and body; RuntimeError for a failed call."""
    answer = json.loads(stdout)
    failed = answer.get("failed")
    if failed:
        raise RuntimeError(
            "gateway request failed: {error}, code {code}, reason {reason}".format(
                **failed
            )
        )
    return answer
