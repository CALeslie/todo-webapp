"""Moderation: admins removing public pins, and the notices that tell the
pin's owner what happened.

When an admin deletes a public pin:
1. the to-do is deleted from the database,
2. its owner gets a Notice with the admin's reason (and a ban end date, if
   the admin chose a ban), shown as a popup the next time they open the site,
3. if there's a ban, the owner's other public pins are made private and they
   can't make pins public again until the ban ends. They can still use their
   own to-do list and map as normal.
"""

from datetime import timedelta

from fastapi import APIRouter, HTTPException, status
from src.auth import AdminUser, CurrentUser, get_user_by
from src.database import DbDep
from src.models import Notice, NoticePublic, PinRemoval, Todo, as_utc, utc_now

router = APIRouter()


@router.delete("/admin/pins/{todo_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["admin"])
async def remove_public_pin(todo_id: int, payload: PinRemoval, db: DbDep, admin: AdminUser):
    """Admins only: delete someone's public pin (the whole to-do), give a
    reason, and optionally ban the owner from public pins for `ban_days`.
    Only public pins can be removed this way (404 otherwise)."""
    row = await db.first("SELECT * FROM todo WHERE id = ?", todo_id)
    todo = None if row is None else Todo.model_validate(row)
    if todo is None or not todo.is_public:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Public pin {todo_id} not found")
    owner = await get_user_by(db, "id", todo.user_id)
    changes = []

    ban_until = None
    if payload.ban_days is not None:
        ban_until = utc_now() + timedelta(days=payload.ban_days)
        # Never shorten a longer ban that's already running.
        if owner.public_ban_until is not None and as_utc(owner.public_ban_until) > ban_until:
            ban_until = as_utc(owner.public_ban_until)
        changes.append(("UPDATE user SET public_ban_until = ? WHERE id = ?", (ban_until, owner.id)))
        # Take the rest of their public pins off everyone's map too.
        changes.append(("UPDATE todo SET is_public = 0 WHERE user_id = ?", (owner.id,)))

    notice = Notice(user_id=owner.id, pin_title=todo.title, reason=payload.reason, ban_until=ban_until)
    changes.append((
        "INSERT INTO notice (user_id, pin_title, reason, ban_until, created_at, seen) VALUES (?, ?, ?, ?, ?, ?)",
        (notice.user_id, notice.pin_title, notice.reason, notice.ban_until, notice.created_at, notice.seen),
    ))
    changes.append(("DELETE FROM todo WHERE id = ?", (todo.id,)))
    await db.batch(changes)  # all or nothing


@router.get("/notices", response_model=list[NoticePublic], tags=["notices"])
async def list_notices(db: DbDep, user: CurrentUser):
    """Your notices that you haven't dismissed yet, oldest first."""
    rows = await db.all("SELECT * FROM notice WHERE user_id = ? AND seen = 0 ORDER BY id", user.id)
    return [Notice.model_validate(row) for row in rows]


@router.post("/notices/{notice_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT, tags=["notices"])
async def dismiss_notice(notice_id: int, db: DbDep, user: CurrentUser):
    """Mark one of your notices as seen, so it doesn't pop up again."""
    notice = await db.first("SELECT user_id FROM notice WHERE id = ?", notice_id)
    if notice is None or notice["user_id"] != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Notice {notice_id} not found")
    await db.run("UPDATE notice SET seen = 1 WHERE id = ?", notice_id)
