"""Tracker Entities client on the httpx2 core.

Covers the unified projects / portfolios / goals surface: the entity itself plus its comments,
checklists, links and attachments. Every method sends one declaration from
:mod:`ycli.yandex.tracker.entities.endpoints`.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from ycli.yandex.core.listing import Listing
from ycli.yandex.core.resource import Resource
from ycli.yandex.tracker.entities import endpoints
from ycli.yandex.tracker.entities.models import (
    ACL,
    Attachment,
    BulkChangeOperation,
    BulkChangeUpdate,
    ChecklistItemInput,
    ChecklistMove,
    Comment,
    CommentUpdate,
    DirectPermissionsUpdate,
    Entity,
    EntityCreate,
    EntityEvent,
    EntitySearch,
    EntityUpdate,
    ExtendedPermissions,
    Link,
    LinkInput,
    PermissionsUpdate,
    ReportCreate,
)

if TYPE_CHECKING:
    from ycli.yandex.models import ItemList
    from ycli.yandex.tracker.models import CommentCreate


def _page_size(limit: int | None) -> int:
    """A positive ``limit`` narrows the page; ``None``/``0`` asks for full pages.

    Args:
        limit: The most items wanted; ``None`` or ``0`` means no cap.

    Returns:
        The page size to request.
    """
    return min(endpoints.RELATIVE_PAGE_SIZE, limit) if limit else endpoints.RELATIVE_PAGE_SIZE


class EntitiesClient(Resource):
    """``/entities/{entity_type}`` and its sub-resources."""

    # ---- core -------------------------------------------------------------------------------

    def create(
        self,
        entity_type: str,
        body: EntityCreate,
        *,
        fields: str | None = None,
    ) -> Entity:
        """``POST /entities/{entity_type}`` — create an entity from a ``{fields: …}`` body.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            body: The new entity, as ``{"fields": {...}}``.
            fields: The comma-separated entity fields to include in the reply.

        Returns:
            The created entity.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import EntityCreate
            >>> tracker.entities.create(
            ...     "project", EntityCreate.model_validate({"fields": {"summary": "Q4 launch"}})
            ... ).id
            '655f'
        """
        return self._session.send(endpoints.create(entity_type, body, fields=fields))

    def get(
        self,
        entity_type: str,
        entity_id: str,
        expand: str | None = None,
        fields: str | None = None,
    ) -> Entity:
        """``GET /entities/{entity_type}/{entity_id}`` → a single entity (raises on non-2xx).

        ``fields`` is a comma-separated selector of extra ``fields`` keys (``summary``,
        ``checklistItems``, ``keyResultItems``, ``metricItems``, …); ``expand=attachments``
        embeds attachment metadata.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            expand: The extras to embed, such as ``attachments``.
            fields: The extra ``fields`` keys to include, comma-separated.

        Returns:
            The entity.

        Examples:
            >>> tracker.entities.get(
            ...     "goal", "g2", expand="attachments", fields="summary,keyResultItems"
            ... ).fields.summary
            'Ship'
        """
        endpoint = endpoints.get(entity_type, entity_id, expand=expand, fields=fields)
        return self._session.send(endpoint)

    def update(
        self,
        entity_type: str,
        entity_id: str,
        body: EntityUpdate,
        *,
        expand: str | None = None,
        fields: str | None = None,
    ) -> Entity:
        """``PATCH /entities/{entity_type}/{entity_id}`` — edit fields/comment/links. Returns it.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            body: The changes: ``fields``, a ``comment`` or ``links``.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.

        Returns:
            The updated entity.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import EntityUpdate
            >>> tracker.entities.update(
            ...     "project",
            ...     "655f04",
            ...     EntityUpdate.model_validate({"fields": {"summary": "Renamed"}}),
            ... ).id
            '655f04'
        """
        return self._session.send(
            endpoints.update(entity_type, entity_id, body, expand=expand, fields=fields)
        )

    def delete(self, entity_type: str, entity_id: str, *, with_board: bool | None = None) -> None:
        """Delete an entity. Pass ``with_board=True`` to delete its board too. Raises on non-2xx.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            with_board: Whether to delete the entity's board too.

        Examples:
            >>> tracker.entities.delete("project", "655f07", with_board=True)
        """
        self._session.send(endpoints.delete(entity_type, entity_id, with_board=with_board))

    def search(
        self,
        entity_type: str,
        body: EntitySearch | None = None,
        *,
        fields: str | None = None,
        limit: int | None = None,
        next: str | None = None,
    ) -> Listing[Entity]:
        """``POST /entities/{entity_type}/_search`` → the matching entities, page by page.

        ``body`` carries ``input`` (substring), ``filter`` (field→value), ``orderBy``,
        ``orderAsc`` and ``rootOnly``. ``fields`` selects extra ``fields`` keys in the results.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            body: The search: ``input``, ``filter``, ``orderBy``, ``orderAsc``, ``rootOnly``.
            fields: The extra ``fields`` keys to include, comma-separated.
            limit: The most entities to return; ``None`` returns every one.
            next: What an earlier call returned as ``next``. The token carries its listing;
                give what is required again, and nothing else but the limit.

        Returns:
            The matching entities.

        Examples:
            >>> tracker.entities.search(
            ...     "project", {"input": "Q4", "filter": {"entityStatus": "in_progress"}}
            ... ).collect().items[0].id
            '655f'
        """
        paged = endpoints.search(
            entity_type, body or EntitySearch(), fields=fields, per_page=_page_size(limit)
        )
        return self._session.iterate(paged, limit=limit, next=next)

    def events_list(
        self,
        entity_type: str,
        entity_id: str,
        *,
        limit: int | None = None,
        next: str | None = None,
        selected: str | None = None,
        new_events_on_top: bool | None = None,
        direction: str | None = None,
    ) -> Listing[EntityEvent]:
        """``GET …/events/_relative`` → flat ``ItemList[EntityEvent]``, draining ``from=<id>``.

        Walks the relative-cursor listing (each page repeats with ``from`` = the last event's
        id) until exhausted or ``limit`` events collected. With ``selected`` the API builds one
        window around that event and does not take ``from``, so that window is all there is.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            limit: The most events to return; ``None`` returns every event.
            next: What an earlier call returned as ``next``. The token carries its listing;
                give what is required again, and nothing else but the limit.
            selected: The id of the event to build the list around, instead of from the start.
            new_events_on_top: Whether to return the newest events first.
            direction: ``forward`` (the API's default) or ``backward``, which inverts
                ``new_events_on_top``.

        Returns:
            The entity's events.

        Examples:
            >>> [event.id for event in tracker.entities.events_list("project", "655f13")]
            ['e1', 'e2']
        """
        paged = endpoints.events_list(
            entity_type,
            entity_id,
            per_page=_page_size(limit),
            selected=selected,
            new_events_on_top=new_events_on_top,
            direction=direction,
        )
        if selected is not None:
            # One window and no page after it: its size goes with the request itself.
            sized = {**paged.endpoint.params, "perPage": _page_size(limit)}
            return Listing.whole(self._session.send(replace(paged.endpoint, params=sized)).events)
        return self._session.iterate(paged, limit=limit, next=next)

    def permissions_get(self, entity_type: str, entity_id: str) -> ExtendedPermissions:
        """``GET …/extendedPermissions`` → access settings (acl + permissionSources).

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.

        Returns:
            The entity's access settings.

        Examples:
            >>> tracker.entities.permissions_get("project", "655f15").acl.read.roles
            ['OWNER']
        """
        return self._session.send(endpoints.permissions_get(entity_type, entity_id))

    def permissions_update(
        self, entity_type: str, entity_id: str, body: PermissionsUpdate
    ) -> ExtendedPermissions:
        """``PATCH …/extendedPermissions`` — set access settings. Returns the new settings.

        The ``acl`` object accepts only ``grant`` / ``revoke`` actions, each mapping an access
        level (``READ``/``WRITE``/``GRANT``) to users/groups/roles.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            body: The ``acl`` with its ``grant`` and ``revoke`` actions.

        Returns:
            The new access settings.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import PermissionsUpdate
            >>> tracker.entities.permissions_update(
            ...     "portfolio",
            ...     "pf16",
            ...     PermissionsUpdate.model_validate(
            ...         {"acl": {"grant": {"READ": {"users": ["8000000000000002"]}}}}
            ...     ),
            ... ).acl.read.users[0].id
            '8000000000000002'
        """
        return self._session.send(endpoints.permissions_update(entity_type, entity_id, body))

    def permissions_get_direct(self, entity_type: str, entity_id: str) -> ACL:
        """``GET …/permissions`` → the direct READ / WRITE / GRANT rights, without inheritance.

        :meth:`permissions_get` is the extended view (``acl`` plus where rights are inherited from).

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.

        Returns:
            The entity's direct rights.

        Examples:
            >>> tracker.entities.permissions_get_direct("project", "655f17").grant.roles
            ['AUTHOR', 'OWNER']
        """
        return self._session.send(endpoints.permissions_get_direct(entity_type, entity_id))

    def permissions_update_direct(
        self, entity_type: str, entity_id: str, body: DirectPermissionsUpdate
    ) -> ACL:
        """``PATCH …/permissions`` — grant and revoke direct rights. Returns the resulting rights.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            body: The rights to grant and to revoke.

        Returns:
            The resulting direct rights.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import ACLInput, ACLPrincipalsInput
            >>> grant = ACLInput(read=ACLPrincipalsInput(users=["ann"]))
            >>> update = DirectPermissionsUpdate(grant=grant)
            >>> tracker.entities.permissions_update_direct("goal", "g18", update).read.users[
            ...     0
            ... ].display
            'Ann'
        """
        return self._session.send(endpoints.permissions_update_direct(entity_type, entity_id, body))

    def update_bulk(self, entity_type: str, body: BulkChangeUpdate) -> BulkChangeOperation:
        """``POST …/bulkchange/_update`` — mass-edit entities (async). Returns the operation.

        The response is a handle whose ``status`` starts at ``CREATED``; poll
        :meth:`bulk_get` with ``id`` until it reaches a terminal status.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            body: The entities to change (``metaEntities``) and the ``values`` to set.

        Returns:
            The started bulk-change operation.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import BulkChangeUpdate
            >>> tracker.entities.update_bulk(
            ...     "project",
            ...     BulkChangeUpdate.model_validate(
            ...         {"metaEntities": ["655f17"], "values": {"comment": "Handed over"}}
            ...     ),
            ... ).status
            'CREATED'
        """
        return self._session.send(endpoints.update_bulk(entity_type, body))

    def bulk_get(self, bulk_id: str) -> BulkChangeOperation:
        """``GET /bulkchange/{bulk_id}`` → the current bulk-change operation status.

        Args:
            bulk_id: The bulk-change operation's id.

        Returns:
            The operation with its current status.

        Examples:
            >>> tracker.entities.bulk_get("658").status
            'COMPLETE'
        """
        return self._session.send(endpoints.bulk_get(bulk_id))

    def reports_create(self, body: ReportCreate) -> Entity:
        """``POST /entities/report/`` — build an issue report from a ``{fields: …}`` body.

        The body carries the report name plus export ``parameters`` (type/format, the issue
        ``filter`` and the column ``fields``); the response is the created ``report`` entity.

        Args:
            body: The report, as ``{"fields": {...}}``.

        Returns:
            The created report entity.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import ReportCreate
            >>> tracker.entities.reports_create(
            ...     ReportCreate.model_validate(
            ...         {
            ...             "fields": {
            ...                 "summary": "Support export",
            ...                 "parameters": {
            ...                     "type": "issueFilterExport",
            ...                     "format": "csv",
            ...                     "filter": {"query": "Queue: SUPPORT"},
            ...                     "fields": ["key", "summary", "assignee"],
            ...                 },
            ...             }
            ...         }
            ...     )
            ... ).entity_type
            'report'
        """
        return self._session.send(endpoints.reports_create(body))

    # ---- comments ---------------------------------------------------------------------------

    def comments_list(
        self, entity_type: str, entity_id: str, expand: str | None = None
    ) -> ItemList[Comment]:
        """``GET …/comments`` → all comments on the entity.

        ``expand`` embeds extras (``html``, ``attachments``, ``reactions``, or ``all``).

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            expand: The extras to embed.

        Returns:
            The entity's comments.

        Examples:
            >>> tracker.entities.comments_list("project", "655f20").root[0].text
            'Готово'
        """
        return self._session.send(endpoints.comments_list(entity_type, entity_id, expand=expand))

    def comments_list_relative(
        self, entity_type: str, entity_id: str, *, limit: int | None = None, next: str | None = None
    ) -> Listing[Comment]:
        """``GET …/comments/_relative`` → flat ``ItemList[Comment]``, draining ``from=<longId>``.

        The paginated twin of :meth:`comments_list`; walks the relative-cursor listing until
        exhausted or ``limit`` comments collected.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            limit: The most comments to return; ``None`` returns every comment.
            next: What an earlier call returned as ``next``. The token carries its listing;
                give what is required again, and nothing else but the limit.

        Returns:
            The entity's comments.

        Examples:
            >>> [
            ...     c.id
            ...     for c in tracker.entities.comments_list_relative("portfolio", "pf22", limit=10)
            ...     .collect()
            ...     .items
            ... ]
            [31, 32]
        """
        paged = endpoints.comments_list_relative(entity_type, entity_id, per_page=_page_size(limit))
        return self._session.iterate(paged, limit=limit, next=next)

    def comments_get(
        self, entity_type: str, entity_id: str, comment_id: str, expand: str | None = None
    ) -> Comment:
        """``GET …/comments/{comment_id}`` → a single comment.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            comment_id: The comment's id.
            expand: The extras to embed.

        Returns:
            The comment.

        Examples:
            >>> tracker.entities.comments_get("project", "655f23", "23").text
            'hi'
        """
        endpoint = endpoints.comments_get(entity_type, entity_id, comment_id, expand=expand)
        return self._session.send(endpoint)

    def comments_create(
        self,
        entity_type: str,
        entity_id: str,
        body: CommentCreate,
        *,
        expand: str | None = None,
        is_add_to_followers: bool | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Comment:
        """``POST …/comments`` — add a comment. Returns the created comment.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            body: The new comment: its text and optional summonees.
            expand: The extra blocks to include in the reply.
            is_add_to_followers: Whether to add the comment's author to the followers; ``None``
                leaves the API's default (it adds).
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The created comment.

        Examples:
            >>> from ycli.yandex.tracker.models import CommentCreate
            >>> tracker.entities.comments_create(
            ...     "project", "655f25", CommentCreate.model_validate({"text": "Готово"})
            ... ).id
            22
        """
        return self._session.send(
            endpoints.comments_create(
                entity_type,
                entity_id,
                body,
                expand=expand,
                is_add_to_followers=is_add_to_followers,
                notify=notify,
                notify_author=notify_author,
            )
        )

    def comments_update(
        self,
        entity_type: str,
        entity_id: str,
        comment_id: str,
        body: CommentUpdate,
        *,
        expand: str | None = None,
        is_add_to_followers: bool | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Comment:
        """``PATCH …/comments/{comment_id}`` — edit a comment. Returns the updated comment.

        The live v3 API only accepts the per-comment route (a PATCH on the ``…/comments``
        collection answers 405), so the comment id travels in the path, not the body.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            comment_id: The comment's id.
            body: The comment fields to change.
            expand: The extra blocks to include in the reply.
            is_add_to_followers: Whether to add the comment's author to the followers; ``None``
                leaves the API's default (it adds).
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated comment.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import CommentUpdate
            >>> tracker.entities.comments_update(
            ...     "goal", "g27", "27", CommentUpdate.model_validate({"text": "Fixed typo"})
            ... ).text
            'Fixed typo'
        """
        endpoint = endpoints.comments_update(
            entity_type,
            entity_id,
            comment_id,
            body,
            expand=expand,
            is_add_to_followers=is_add_to_followers,
            notify=notify,
            notify_author=notify_author,
        )
        return self._session.send(endpoint)

    def comments_delete(
        self,
        entity_type: str,
        entity_id: str,
        comment_id: str,
        *,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> None:
        """Delete a comment from an entity. Raises on non-2xx.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            comment_id: The comment's id.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Examples:
            >>> tracker.entities.comments_delete("portfolio", "pf28", "28")
        """
        self._session.send(
            endpoints.comments_delete(
                entity_type, entity_id, comment_id, notify=notify, notify_author=notify_author
            )
        )

    # ---- checklists -------------------------------------------------------------------------

    def checklists_create(
        self,
        entity_type: str,
        entity_id: str,
        body: ItemList[ChecklistItemInput],
        *,
        expand: str | None = None,
        fields: str | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Entity:
        """``POST …/checklistItems`` — add items (``body`` is a JSON array). Returns the entity.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            body: The items to add.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated entity.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import ChecklistItemInput
            >>> from ycli.yandex.models import ItemList
            >>> tracker.entities.checklists_create(
            ...     "project",
            ...     "655f29",
            ...     ItemList[ChecklistItemInput].model_validate(
            ...         [{"text": "Draft"}, {"text": "Review"}]
            ...     ),
            ... ).id
            '655f29'
        """
        return self._session.send(
            endpoints.checklists_create(
                entity_type,
                entity_id,
                body,
                expand=expand,
                fields=fields,
                notify=notify,
                notify_author=notify_author,
            )
        )

    def checklists_update(
        self,
        entity_type: str,
        entity_id: str,
        body: ItemList[ChecklistItemInput],
        *,
        expand: str | None = None,
        fields: str | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Entity:
        """``PATCH …/checklistItems`` — replace items (``body`` is a JSON array of ``{id, …}``).

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            body: The items to replace, each with its ``id``.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated entity.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import ChecklistItemInput
            >>> from ycli.yandex.models import ItemList
            >>> tracker.entities.checklists_update(
            ...     "goal",
            ...     "g30",
            ...     ItemList[ChecklistItemInput].model_validate(
            ...         [{"id": "5f", "text": "Renamed"}, {"id": "6a", "text": "Second"}]
            ...     ),
            ... ).id
            'g30'
        """
        return self._session.send(
            endpoints.checklists_update(
                entity_type,
                entity_id,
                body,
                expand=expand,
                fields=fields,
                notify=notify,
                notify_author=notify_author,
            )
        )

    def checklists_items_update(
        self,
        entity_type: str,
        entity_id: str,
        item_id: str,
        body: ChecklistItemInput,
        *,
        expand: str | None = None,
        fields: str | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Entity:
        """``PATCH …/checklistItems/{item_id}`` — edit one item. Returns the entity.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            item_id: The checklist item's id.
            body: The item fields to change.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated entity.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import ChecklistItemInput
            >>> tracker.entities.checklists_items_update(
            ...     "portfolio",
            ...     "pf32",
            ...     "1f",
            ...     ChecklistItemInput.model_validate({"text": "Sign off", "checked": True}),
            ... ).id
            'pf32'
        """
        endpoint = endpoints.checklists_items_update(
            entity_type,
            entity_id,
            item_id,
            body,
            expand=expand,
            fields=fields,
            notify=notify,
            notify_author=notify_author,
        )
        return self._session.send(endpoint)

    def checklists_delete(
        self,
        entity_type: str,
        entity_id: str,
        *,
        expand: str | None = None,
        fields: str | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Entity:
        """``DELETE …/checklistItems`` — clear the whole checklist. Returns the entity.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated entity.

        Examples:
            >>> tracker.entities.checklists_delete("project", "655f34").id
            '655f34'
        """
        return self._session.send(
            endpoints.checklists_delete(
                entity_type,
                entity_id,
                expand=expand,
                fields=fields,
                notify=notify,
                notify_author=notify_author,
            )
        )

    def checklists_items_delete(
        self,
        entity_type: str,
        entity_id: str,
        item_id: str,
        *,
        expand: str | None = None,
        fields: str | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Entity:
        """``DELETE …/checklistItems/{item_id}`` — remove one item. Returns the entity.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            item_id: The checklist item's id.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated entity.

        Examples:
            >>> tracker.entities.checklists_items_delete("goal", "g35", "3f").id
            'g35'
        """
        return self._session.send(
            endpoints.checklists_items_delete(
                entity_type,
                entity_id,
                item_id,
                expand=expand,
                fields=fields,
                notify=notify,
                notify_author=notify_author,
            )
        )

    def checklists_move(
        self,
        entity_type: str,
        entity_id: str,
        item_id: str,
        body: ChecklistMove,
        *,
        expand: str | None = None,
        fields: str | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Entity:
        """``POST …/checklistItems/{item_id}/_move`` — reorder an item. Returns the entity.

        ``body`` is ``{"before": "<item id>"}``.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            item_id: The checklist item's id.
            body: The new position, as ``{"before": "<item id>"}``.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated entity.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import ChecklistMove
            >>> tracker.entities.checklists_move(
            ...     "portfolio", "pf36", "4f", ChecklistMove.model_validate({"before": "5a"})
            ... ).id
            'pf36'
        """
        endpoint = endpoints.checklists_move(
            entity_type,
            entity_id,
            item_id,
            body,
            expand=expand,
            fields=fields,
            notify=notify,
            notify_author=notify_author,
        )
        return self._session.send(endpoint)

    # ---- links ------------------------------------------------------------------------------

    def links_list(
        self, entity_type: str, entity_id: str, fields: str | None = None
    ) -> ItemList[Link]:
        """``GET …/links`` → the entity's links to other entities.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            fields: The extra link fields to include, comma-separated.

        Returns:
            The entity's links.

        Examples:
            >>> tracker.entities.links_list("project", "655f38").root[0].type
            'relates'
        """
        return self._session.send(endpoints.links_list(entity_type, entity_id, fields=fields))

    def links_create(self, entity_type: str, entity_id: str, body: LinkInput) -> None:
        """Create a link (``body`` is ``{relationship, entity}``). Raises on non-2xx.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            body: The link, as ``{"relationship": ..., "entity": ...}``.

        Examples:
            >>> from ycli.yandex.tracker.entities.models import LinkInput
            >>> tracker.entities.links_create(
            ...     "portfolio",
            ...     "pf40",
            ...     LinkInput.model_validate({"relationship": "depends on", "entity": "pf41"}),
            ... )
        """
        self._session.send(endpoints.links_create(entity_type, entity_id, body))

    def links_delete(self, entity_type: str, entity_id: str, right: str) -> None:
        """Delete the link to entity ``right``. Raises on non-2xx.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            right: The id of the linked entity.

        Examples:
            >>> tracker.entities.links_delete("goal", "g42", "g43")
        """
        self._session.send(endpoints.links_delete(entity_type, entity_id, right))

    # ---- attachments ------------------------------------------------------------------------

    def attachments_list(self, entity_type: str, entity_id: str) -> ItemList[Attachment]:
        """``GET …/attachments`` → files attached to the entity (metadata only).

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.

        Returns:
            The entity's attachments.

        Examples:
            >>> tracker.entities.attachments_list("project", "655f44").root[0].name
            'Shops.csv'
        """
        return self._session.send(endpoints.attachments_list(entity_type, entity_id))

    def attachments_get(self, entity_type: str, entity_id: str, file_id: str) -> Attachment:
        """``GET …/attachments/{file_id}`` → one attachment's metadata (name, size, download URL).

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            file_id: The attachment's id.

        Returns:
            The attachment's metadata.

        Examples:
            >>> tracker.entities.attachments_get("goal", "g45", "45").name
            'flowers.jpg'
        """
        return self._session.send(endpoints.attachments_get(entity_type, entity_id, file_id))

    def attachments_download(self, file_id: str, filename: str) -> bytes:
        r"""Download an attachment's raw bytes (a non-2xx answer raises a typed error).

        The CLI writes the bytes to a file or stdout; the MCP tool hands it over as a file.
        ``file_id`` and ``filename`` come from :meth:`attachments_list` / :meth:`attachments_get`
        (the ``id`` and ``name`` fields).

        Args:
            file_id: The attachment's id.
            filename: The attachment's file name.

        Returns:
            The attachment's raw bytes.

        Examples:
            >>> tracker.entities.attachments_download("46", "flowers.jpg")[:4]
            b'\xff\xd8\xff\xe0'
        """
        return self._session.send(endpoints.attachments_download(file_id, filename))

    def attachments_attach(
        self,
        entity_type: str,
        entity_id: str,
        temp_file_id: str,
        *,
        expand: str | None = None,
        fields: str | None = None,
        notify: bool | None = None,
        notify_author: bool | None = None,
    ) -> Entity:
        """``POST …/attachments/{temp_file_id}`` — attach a previously uploaded temp file.

        Returns the updated entity. ``temp_file_id`` is the id of a file uploaded to the temp
        attachments endpoint.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            temp_file_id: The id of the uploaded temporary file.
            expand: The extra blocks to include in the reply.
            fields: The comma-separated entity fields to include in the reply.
            notify: Whether to notify the users in the entity's fields; ``None`` leaves the API's
                default (it notifies).
            notify_author: Whether to notify the author of the change; ``None`` leaves the API's
                default (it does not).

        Returns:
            The updated entity.

        Examples:
            >>> tracker.entities.attachments_attach("portfolio", "pf47", "tmp47").id
            'pf47'
        """
        return self._session.send(
            endpoints.attachments_attach(
                entity_type,
                entity_id,
                temp_file_id,
                expand=expand,
                fields=fields,
                notify=notify,
                notify_author=notify_author,
            )
        )

    def attachments_delete(self, entity_type: str, entity_id: str, file_id: str) -> None:
        """Detach a file from an entity. Raises on non-2xx.

        The live API answers with an empty body.

        Args:
            entity_type: The entity type (``project``, ``portfolio`` or ``goal``).
            entity_id: The entity's id.
            file_id: The attachment's id.

        Examples:
            >>> tracker.entities.attachments_delete("project", "655f48", "48")
        """
        self._session.send(endpoints.attachments_delete(entity_type, entity_id, file_id))
