from django.urls import path

from . import activity, emails, notifications, reports, views, work_requests

urlpatterns = [
    path("", views.home, name="home"),
    path("my-tasks/", views.my_tasks, name="my_tasks"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("activity/", activity.activity_feed, name="activity"),
    path("notifications/", notifications.notification_list, name="notification_list"),
    path("notifications/read-all/", notifications.notification_read_all, name="notification_read_all"),
    path("notifications/<int:pk>/", notifications.notification_open, name="notification_open"),
    # Release 1.6: requests (projects/work_requests.py)
    path("requests/", work_requests.request_list, name="request_list"),
    path("requests/new/", work_requests.request_new, name="request_new"),
    path("requests/<int:pk>/", work_requests.request_detail, name="request_detail"),
    path("requests/<int:pk>/file/", work_requests.request_file, name="request_file"),
    path("reminders/preview/", emails.reminder_preview, name="reminder_preview"),
    path("projects/", views.project_list, name="project_list"),
    path("projects/new/", views.project_create, name="project_create"),
    path("projects/<int:pk>/", views.project_detail, name="project_detail"),
    path("projects/<int:pk>/edit/", views.project_edit, name="project_edit"),
    path("projects/<int:pk>/delete/", views.project_delete, name="project_delete"),
    path("projects/<int:pk>/archive/", views.project_archive, name="project_archive"),  # release 1.6
    path("projects/<int:pk>/restore/", views.project_restore, name="project_restore"),
    path("projects/<int:pk>/team/add/", views.team_add, name="team_add"),
    path("projects/<int:pk>/team/<int:user_pk>/remove/", views.team_remove, name="team_remove"),
    path("projects/<int:pk>/team/<int:user_pk>/manager/", views.team_manager, name="team_manager"),
    path("projects/<int:pk>/board/", views.project_board, name="project_board"),
    path("projects/<int:pk>/timeline/", views.project_gantt, name="project_gantt"),
    path("projects/<int:pk>/report/", reports.project_report, name="project_report"),
    path("projects/<int:pk>/export.xlsx", reports.project_tasks_excel, name="project_tasks_excel"),
    path("projects/export.xlsx", reports.projects_excel, name="projects_excel"),
    path("projects/<int:project_pk>/tasks/new/", views.task_create, name="task_create"),
    path("tasks/<int:pk>/", views.task_detail, name="task_detail"),
    path("tasks/<int:pk>/edit/", views.task_edit, name="task_edit"),
    path("tasks/<int:pk>/status/", views.task_status, name="task_status"),
    path("tasks/<int:pk>/delete/", views.task_delete, name="task_delete"),
    path("tasks/<int:pk>/archive/", views.task_archive, name="task_archive"),  # release 1.6
    path("tasks/<int:pk>/restore/", views.task_restore, name="task_restore"),
    path("tasks/<int:pk>/move/", views.task_move, name="task_move"),
    path("tasks/<int:pk>/dates/", views.task_dates, name="task_dates"),
    path("tasks/<int:task_pk>/comments/add/", views.comment_add, name="comment_add"),
    path("comments/<int:pk>/delete/", views.comment_delete, name="comment_delete"),
    path("tasks/<int:task_pk>/files/add/", views.attachment_add, name="attachment_add"),
    path("files/<int:pk>/delete/", views.attachment_delete, name="attachment_delete"),
    path("files/<int:pk>/preview/", views.attachment_preview, name="attachment_preview"),
]
