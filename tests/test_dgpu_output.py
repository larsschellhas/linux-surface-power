"""tools/dgpu_output.py: the installers' question whether the blob has a dGPU limit."""
import contextlib
import io
import os
import tempfile
import unittest

from helpers import G, LIMITS, TEMP, BlobBuilder

from surface_power.tools import dgpu_output


def blob(channel):
    b = BlobBuilder()
    b.input_channel(TEMP, 509, 3681, 2731)
    b.line(G["pass_through"], 1, [(TEMP, 509)], [(LIMITS, channel)], [50000])
    return b.text()


class DgpuOutput(unittest.TestCase):
    def ask(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "blob.csv")
            with open(path, "w") as f:
                f.write(text)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return dgpu_output.main(["--blob", path])

    def test_a_blob_with_the_dgpu_limit(self):
        self.assertEqual(self.ask(blob(201)), 0)

    def test_a_blob_without_it(self):
        self.assertEqual(self.ask(blob(51)), 1)

    def test_an_unreadable_blob_is_not_a_no(self):
        self.assertEqual(self.ask("not a blob"), 2)


if __name__ == "__main__":
    unittest.main()
