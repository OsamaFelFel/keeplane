# Result store context cases

RSC-01 the tool server gets the relay's address and no sign-in token; RSC-02 the relay sends a
store's call to the server of the profile used, with that sign-in, only under `/api/ext/`;
RSC-03 with no store installed nothing is added (RSC-03b: nor with a store installed and the
tool-result cache off); RSC-04 signed out configures nothing; RSC-05 the
tool server configures the store with the address and the one-turn token; RSC-06 nothing
without a local address and a token.
