"""Filter, sort and group a list (release 1.6): one reusable piece for every list that needs it (the Tasks page, the
project list, the ticket queue). A list says which filters, sorts and groups it offers; the choices live in the address
(?status=...&sort=-due&group=project), so a filtered view can be kept as a bookmark or sent to a colleague.

Everything runs on the server, on a queryset the page already limited to what the viewer may see: a filter can only
narrow it down, and its choices (projects, people) come from that same queryset. Grouping is done on the page shown
(the list is sorted by the group first, so each group comes in one piece). Pages of PER_PAGE rows.

Use: controls = ListControls(request, queryset, filters=[...], sorts=[...], default_sort="due", groups=[...])
     then in the template: {% include "includes/list_controls.html" %}, controls.groups, controls.headers.<key>.
"""

from dataclasses import dataclass, field
from typing import Callable

from django.core.paginator import Paginator
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

PER_PAGE = 50


@dataclass
class Filter:
    name: str  # the parameter in the address
    label: str
    options: Callable  # () -> [(value, label)] (called once per page)
    apply: Callable  # (queryset, value) -> queryset
    default: str = ""  # the value used when the address has none ("" = no filter)


@dataclass
class Sort:
    key: str
    label: str
    fields: tuple  # order_by() fields for the ascending order


@dataclass
class Group:
    key: str
    label: str
    fields: tuple  # order_by() fields that keep each group in one piece
    title: Callable  # (item) -> the group's title, shown above its rows


@dataclass
class Header:
    label: str
    url: str
    arrow: str = ""  # "↑", "↓" or nothing


@dataclass
class ListControls:
    request: object
    queryset: object
    filters: list = field(default_factory=list)
    search: tuple = ()  # the fields "q" looks in (icontains)
    sorts: list = field(default_factory=list)
    default_sort: str = ""
    groups: list = field(default_factory=list)
    default_group: str = ""
    extra_params: tuple = ()  # the page's own parameters, kept in every link (like the project list's "status")
    prefetch: tuple = ()  # prefetch_related() for the page shown (like a project's team)

    def __post_init__(self):
        params = self.request.GET
        queryset = self.queryset
        # Filters: only a value among the filter's own choices is used
        self.active = []  # (filter, value, label of the value)
        self.filter_choices = []  # (filter, chosen value, [(value, label)])
        for one in self.filters:
            options = [(str(value), label) for value, label in one.options()]
            value = params.get(one.name, one.default)
            labels = dict(options)
            if value not in labels:
                value = one.default
            if value:
                queryset = one.apply(queryset, value)
                if value != one.default:
                    self.active.append((one, value, labels[value]))
            self.filter_choices.append((one, value, options))
        self.query = params.get("q", "").strip()
        if self.search and self.query:
            match = Q()
            for name in self.search:
                match |= Q(**{f"{name}__icontains": self.query})
            queryset = queryset.filter(match)
        # Sort: "due" ascending, "-due" descending; anything else gives the default
        sorts = {sort.key: sort for sort in self.sorts}
        self.sort = params.get("sort", self.default_sort)
        if self.sort.lstrip("-") not in sorts:
            self.sort = self.default_sort
        descending = self.sort.startswith("-")
        chosen = sorts.get(self.sort.lstrip("-"))
        order = []
        if chosen:
            order = [self.reverse(name) if descending else name for name in chosen.fields]
        # Group: sorted by the group first
        groups = {group.key: group for group in self.groups}
        self.group = params.get("group", self.default_group)
        if self.group not in groups:
            self.group = ""
        if self.group:
            order = list(groups[self.group].fields) + order
        if order:
            queryset = queryset.order_by(*order, "pk")
        self.results = queryset  # every row, filtered and sorted (for an export of the same list)
        if self.prefetch:
            queryset = queryset.prefetch_related(*self.prefetch)
        self.page = Paginator(queryset, PER_PAGE).get_page(params.get("page"))
        rows = list(self.page.object_list)
        if self.group:
            title = groups[self.group].title
            self.grouped = []
            for row in rows:
                name = title(row)
                if not self.grouped or self.grouped[-1][0] != name:
                    self.grouped.append((name, []))
                self.grouped[-1][1].append(row)
        else:
            self.grouped = [(None, rows)]
        self.group_choices = [("", _("No grouping"))] + [(group.key, group.label) for group in self.groups]
        self.headers = {sort.key: self.header(sort) for sort in self.sorts}
        self.filtered = bool(self.active or self.query)

    @staticmethod
    def reverse(name):
        return name[1:] if name.startswith("-") else f"-{name}"

    def kept(self):
        """The parameters every link keeps: the filters, the search, the sort, the group and the page's own."""
        params = {one.name: value for one, value, _label in self.active}
        if self.query:
            params["q"] = self.query
        if self.sort and self.sort != self.default_sort:
            params["sort"] = self.sort
        if self.group != self.default_group:
            params["group"] = self.group
        for name in self.extra_params:
            if self.request.GET.get(name):
                params[name] = self.request.GET[name]
        return params

    def url(self, **changes):
        params = {**self.kept(), **changes}
        params = {name: value for name, value in params.items() if value not in ("", None)}
        query = "&".join(f"{name}={self.quote(value)}" for name, value in params.items())
        return f"?{query}" if query else "?"

    @staticmethod
    def quote(value):
        from urllib.parse import quote

        return quote(str(value), safe="")

    def header(self, sort):
        """A column title that sorts by it (again: the other way)."""
        if self.sort == sort.key:
            return Header(sort.label, self.url(sort=f"-{sort.key}", page=""), "↑")
        if self.sort == f"-{sort.key}":
            return Header(sort.label, self.url(sort=sort.key, page=""), "↓")
        return Header(sort.label, self.url(sort=sort.key, page=""))

    @property
    def removals(self):
        """(label, value label, url without it) for each active filter, and the search."""
        items = [(one.label, label, self.url(**{one.name: "", "page": ""})) for one, _value, label in self.active]
        if self.query:
            items.append((_("Search"), self.query, self.url(q="", page="")))
        return items

    @property
    def clear_url(self):
        """The same list without its filters and search (the sort, the group and the page's own choices stay)."""
        return self.url(page="", q="", **{one.name: "" for one, _value, _label in self.active})

    @property
    def previous_url(self):
        return self.url(page=self.page.previous_page_number()) if self.page.has_previous() else ""

    @property
    def next_url(self):
        return self.url(page=self.page.next_page_number()) if self.page.has_next() else ""

    @property
    def hidden_params(self):
        """The page's own parameters, kept by the form of the controls."""
        return [(name, self.request.GET[name]) for name in self.extra_params if self.request.GET.get(name)]
