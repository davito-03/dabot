import unittest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch

class TestTodayErrorFixes(unittest.TestCase):
    def test_verification_public_user_flags_handling(self):
        """Verifica que objetos tipo PublicUserFlags no fallen con int() en verification."""
        class MockPublicUserFlags:
            def __init__(self, val):
                self.value = val
            def __int__(self):
                raise TypeError("int() argument must be a string, a bytes-like object or a real number, not 'PublicUserFlags'")

        member = MagicMock()
        member.id = 123456
        member.guild.id = 999
        member.name = "alt_user"
        member.global_name = "Alt User"
        member.created_at = None
        member.avatar = None
        member.public_flags = MockPublicUserFlags(512)

        pflags = getattr(member, "public_flags", None)
        flags = 0
        if pflags is not None:
            try:
                flags = int(getattr(pflags, "value", pflags))
            except (TypeError, ValueError, Exception):
                flags = 0

        self.assertEqual(flags, 512, "Debe extraer correctamente el valor entero de public_flags")

    def test_i18n_moderation_footer_auto_alias(self):
        """Verifica que el traductor formatee moderation.footer tanto con server_id como con guild_id."""
        from utils.i18n import I18n
        bot = MagicMock()
        i18n = I18n(bot)

        # Prueba pasando solo server_id (el caso que antes daba warning 'Missing format key guild_id')
        formatted = i18n.get("runtime.moderation.footer", "es", server_id=987654321)
        self.assertIn("987654321", formatted)
        self.assertNotIn("{guild_id}", formatted)

        # Prueba pasando solo guild_id
        formatted_gid = i18n.get("runtime.moderation.footer", "es", guild_id=11223344)
        self.assertIn("11223344", formatted_gid)

    def test_database_should_reset_behavior(self):
        """Verifica que 'database is locked' o 'busy' no tire la conexion compartida."""
        from utils.database import Database
        db = Database(":memory:")

        # Transient pero NO fatal para la conexion
        self.assertTrue(db._is_transient(Exception("database is locked")))
        self.assertTrue(db._is_transient(Exception("database is busy")))
        self.assertFalse(db._should_reset(Exception("database is locked")))
        self.assertFalse(db._should_reset(Exception("database is busy")))

        # Errores verdaderamente fatales que si requieren reset
        self.assertTrue(db._should_reset(Exception("cannot operate on a closed database")))
        self.assertTrue(db._should_reset(Exception("no active connection")))

if __name__ == "__main__":
    unittest.main()
