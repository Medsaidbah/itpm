from django.apps import AppConfig


class ProjectsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'projects'

    def ready(self):
        # Release 1.6: the guard that keeps archived projects and tasks read-only, on every path (projects/archive.py)
        from . import archive  # noqa: F401
