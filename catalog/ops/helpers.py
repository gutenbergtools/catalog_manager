"""Common plumbing for catalog edit operations."""

from sqlalchemy import and_, delete, select, text
from sqlalchemy.dialects.postgresql import insert

from .. import catalog as c
from ..clean import PG_INT_MAX, Bad, F, IdField, Posted, cleaned, jsonable, stale

# Framework

OPS = {}
ACTIONS = ("create", "update", "delete", "link", "unlink")


def get(name):
    op = OPS.get(name)
    if not op:
        raise Bad("Unknown change type.")
    return op


class Op:
    """One catalog edit: read the old row, validate the form, apply the change."""

    def __init__(
        self,
        name,
        form=None,
        domain="catalog",
        snapshot=None,
        validate=None,
        apply=None,
        changelog_sql=None,
        keep=None,
        optional_pk=True,
        actions=("create", "update", "delete"),
    ):
        self.name, self.domain, self.form = name, domain, form
        # The actions this op implements. Anything else is refused before the
        # form is bound: "delete" relaxes every field but the pk, which on a
        # form without one would let empty values through to the queries.
        self.actions = tuple(actions)
        self.fields = tuple(form.base_fields) if form else ()
        self.keep, self.optional_pk = keep, optional_pk
        self._snap, self._val, self._apply = snapshot, validate, apply
        self._changelog = changelog_sql
        OPS[name] = self

    def parse(self, post):
        return Posted(
            ((field, post.get(field, "")) for field in self.fields),
            (field for field in self.fields if field.startswith("was_") and field in post),
        )

    def snapshot(self, session, data):
        return self._snap(session, data) if self._snap else None

    def allow(self, action):
        if action not in self.actions:
            raise Bad("That is not a valid action.")

    def validate(self, session, action, data, before):
        self.allow(action)
        bound = cleaned(self.form, data, action, keep=self.keep, optional_pk=self.optional_pk)
        after = jsonable(self._val(session, action, bound, before))
        return {key: value for key, value in after.items() if not key.startswith("was_")}

    def apply(self, session, action, before, after):
        return self._apply(session, action, before, after)

    def changelog_sql(self, action, before, after):
        """SQL for this edit, when the op has a hand-written builder."""
        return self._changelog(action, before, after) if self._changelog else None


# Helpers

_m = c._models


def _ids(session, column, where=None):
    return set(session.scalars(select(column) if where is None else select(column).where(where)).all())


def _pick(row, keys):
    return None if row is None else {key: row[key] for key in keys}


def _need(before, kind):
    if not before:
        raise Bad("No such %s." % kind)


def _refuse_stale(before, data, keys):
    if stale(before, data, keys):
        raise Bad("This record changed after you opened it. Reload, then save again.")


def lock_row(session, model, pk, pk_attr="pk"):
    """Lock one row by primary key without joining related tables.

    ``session.get(..., with_for_update=True)`` can emit ``FOR UPDATE`` over an
    outer join when the model eagerly loads a collection (authors → aliases).
    Postgres refuses that. Selecting only the pk column locks the base row.
    """
    col = getattr(model, pk_attr)
    if session.scalar(select(col).where(col == pk).with_for_update()) is None:
        return None
    return session.get(model, pk, populate_existing=True)


def apply_row(session, model, action, after, values, pk_attr="pk", honor_pk=True):
    if action == "delete":
        result = session.execute(delete(model).where(getattr(model, pk_attr) == after["pk"]))
        if not result.rowcount:
            raise Bad("That record no longer exists.")
        return after
    if action == "create":
        kwargs = dict(values)
        if honor_pk and after.get("pk") is not None:
            kwargs[pk_attr] = after["pk"]
        row = model(**kwargs)
        session.add(row)
        session.flush()
        after["pk"] = getattr(row, pk_attr)
        return after
    if action != "update":
        raise Bad("That is not a valid action.")
    # Lock the row for the rest of the transaction: the snapshot was read
    # earlier, so another cataloger may have changed or deleted it since.
    row = lock_row(session, model, after["pk"], pk_attr)
    if row is None:
        raise Bad("That record no longer exists.")
    for key, value in values.items():
        setattr(row, key, value)
    return after


def link_apply(session, table, action, keys, values=None):
    """Insert a link row (idempotent) or delete it by its key columns."""
    if action == "link":
        result = session.execute(insert(table).values(**keys, **(values or {})).on_conflict_do_nothing())
        if not result.rowcount:
            raise Bad("This link already exists.")
    elif action == "unlink":
        result = session.execute(
            delete(table).where(and_(*(getattr(table.c, key) == value for key, value in keys.items())))
        )
        if not result.rowcount:
            raise Bad("This link no longer exists.")
    else:
        raise Bad("That is not a valid action.")


def snap_pk(getter):
    def snapshot(session, data):
        raw = str(data.get("pk") or "").strip()
        if not raw:
            return None
        if not (raw.isascii() and raw.isdigit()) or len(raw) > 10:
            raise Bad("That is not a valid id.")
        pk = int(raw)
        if pk < 1 or pk > PG_INT_MAX:
            raise Bad("That is not a valid id.")
        return getter(session, pk)

    return snapshot


def exists_state(action, before, kind):
    if action in ("create", "link") and before:
        raise Bad("Already linked." if action == "link" else "That %s already exists." % kind)
    if action in ("update", "unlink", "delete") and not before:
        raise Bad("Not linked." if action == "unlink" else "No such %s." % kind)


def _child_val(session, action, data, before, kind, fk, fk_name, exists):
    value = data.get(fk)
    if action == "delete":
        _need(before, kind)
        # Ignore a posted parent on delete: the snapshot knows the real one,
        # so a mismatched value cannot move the refresh/audit to another row.
        value = before.get(fk)
        if not exists(session, value):
            raise Bad("No such %s." % fk_name)
        return {"pk": data["pk"], fk: value}
    if value in (None, ""):
        raise Bad("Choose a %s." % fk_name)
    if not exists(session, value):
        raise Bad("No such %s." % fk_name)
    if action in ("update", "unlink"):
        _need(before, kind)
        if before.get(fk) != value:
            raise Bad("This %s belongs to a different %s." % (kind, fk_name))
    return data


def _model_exists(model_name, cast=None):
    """An existence check for add_link, by model name and optional pk cast."""

    def exists(session, value):
        try:
            key = cast(value) if cast else value
        except (TypeError, ValueError):
            return False
        return session.get(getattr(_m(), model_name), key) is not None

    return exists


def refresh_book_title(session, book_pk):
    """Recompute books.title/nonfiling from MARC 240/245/246.

    The catalogue database derives books.title with a trigger, so touching the
    row is how a changed MARC title becomes visible.
    """
    session.execute(text("update books set title = title where pk = :pk"), {"pk": book_pk})


# Factories


def add_link(name, table_name, field, other_name, exists, other_field=None):
    """Register a link op between one book and one other entity."""
    form = F(
        **{
            "fk_books": IdField(),
            field: other_field or IdField(),
        }
    )

    def snapshot(session, data):
        book, other = data.get("fk_books"), data.get(field)
        if book in (None, "") or other in (None, ""):
            return None
        bound = cleaned(form, data)
        row = c.linked(session, getattr(_m(), table_name), bound["fk_books"], field, bound[field])
        return None if row is None else {"fk_books": bound["fk_books"], field: bound[field]}

    def validate(session, action, data, before):
        # Serialize link edits on the book so two requests cannot race.
        session.execute(select(_m().Book.pk).where(_m().Book.pk == data["fk_books"]).with_for_update())
        if not c.exists_book(session, data["fk_books"]):
            raise Bad("No such ebook.")
        if not exists(session, data[field]):
            raise Bad("That %s is not in the catalog." % other_name)
        exists_state(action, before, other_name)
        return {"fk_books": data["fk_books"], field: data[field]}

    def apply(session, action, before, after):
        link_apply(
            session,
            getattr(_m(), table_name),
            action,
            {"fk_books": after["fk_books"], field: after[field]},
        )
        return after

    Op(
        name,
        form=form,
        snapshot=snapshot,
        validate=validate,
        apply=apply,
        actions=("link", "unlink"),
    )


def add_entity(name, model, pk_name, label_field, form, str_pk=False, in_use=None, in_use_msg=None, stale_keys=None):
    """Register create/update/delete for a simple labelled entity."""

    def snapshot(session, data):
        raw = data.get("pk")
        if raw in (None, ""):
            return None
        bound = cleaned(form, {"pk": raw}, action="delete")
        # Lock now: the stale check happens later and must not validate
        # against a row another transaction has already changed.
        row = lock_row(session, getattr(_m(), model), bound["pk"], pk_name)
        return None if row is None else {"pk": getattr(row, pk_name), label_field: getattr(row, label_field)}

    def validate(session, action, data, before):
        if action == "delete":
            _need(before, name)
            # Lock the entity: a link inserted between the count and the
            # delete would otherwise slip past the in-use check.
            if lock_row(session, getattr(_m(), model), data["pk"], pk_name) is None:
                raise Bad("No such %s." % name)
            if in_use and in_use(session, data["pk"]):
                raise Bad(in_use_msg or "Unlink this %s from every book before deleting." % name)
            return {"pk": data["pk"]}
        exists_state(action, before, name)
        _refuse_stale(before, data, stale_keys or (label_field,))
        return {"pk": data["pk"], label_field: data.get(label_field) or data.get(name)}

    def apply(session, action, before, after):
        return apply_row(
            session,
            getattr(_m(), model),
            action,
            after,
            {label_field: after[label_field]} if action != "delete" else {},
            pk_name,
            # A client-supplied pk would not advance the sequence.
            honor_pk=str_pk,
        )

    Op(name, form=form, optional_pk=not str_pk, snapshot=snapshot, validate=validate, apply=apply)
