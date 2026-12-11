"""A test-only extension that writes to standard output, at import and in a handler."""

import os

print("NOISE AT IMPORT")
os.write(1, b"RAW WRITE AT IMPORT\n")


class Tool:
    name = "kb_noisy"
    description = "Writes to descriptor 1."
    argument = "text"
    argument_description = "Any short text"

    @staticmethod
    def handler(knowledge_dir, index_dir, value):
        print("NOISE IN HANDLER")
        os.write(1, b"RAW WRITE IN HANDLER\n")
        return "quiet"


TOOL = Tool()
