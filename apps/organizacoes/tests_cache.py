from django.core.cache import cache
from django.core.management.sql import emit_post_migrate_signal
from django.db import connection
from django.test import TestCase


class TabelaDeCacheTest(TestCase):
    def test_migrate_cria_a_tabela_de_cache(self):
        # Sem a tabela, o login (que conta as tentativas no cache) daria erro 500
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE cache_mensalize")
        self.assertNotIn("cache_mensalize", connection.introspection.table_names())

        emit_post_migrate_signal(verbosity=0, interactive=False, db="default")

        self.assertIn("cache_mensalize", connection.introspection.table_names())
        cache.set("chave", 1)
        self.assertEqual(cache.get("chave"), 1)
