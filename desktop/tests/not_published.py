"""Tests that need data this repository does not hold: recordings of a real DMX / RDM bus, files made from
them, or data taken from OWON's firmware. They are skipped here. With your own data in place, take the
decorator off."""
import unittest

not_published = unittest.skip("needs data that is not published (a real-bus recording, or data from OWON's firmware)")
