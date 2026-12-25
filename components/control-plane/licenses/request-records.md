# Request records: components, notices and sources

`requirements-records.txt` pins the two packages that read a gateway's export of
request records, each by SHA-256. Every app image installs them; they are
imported only when request records are turned on, which nothing does yet.

| Component | Version | Licence |
| --- | --- | --- |
| opentelemetry-proto | 1.46.2 | Apache-2.0 |
| protobuf | 7.37.1 | BSD-3-Clause |

`request-records.json` records each exact wheel and its hash, the matching
published source archive and its hash, and the hash of the licence file inside
the wheel. The installed wheel metadata keeps that file; preserve it when
redistributing an image.

The image gets `protobuf`'s pure-Python wheel: the Alpine base has no matching
binary wheel, and nothing is compiled. It decodes far more slowly than the
compiled version. That is bounded by the size of a post, which only the holder of
the record credential can send.
