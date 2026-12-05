"""Học sinh trong lớp (tên, tài khoản do giáo viên tạo), bảng xếp hạng và chuỗi làm bài (streak)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BeforeValidator, Field, StringConstraints, field_validator
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from . import supabase_admin as admin
from .assignment_schema import Snapshot, assignments, versions
from .auth import Actor, Teacher, User
from .catalog import Input
from .catalog_schema import classes, memberships, student_profiles
from .database import Database
from .grading_schema import grading_runs
from .review_schema import review_actions
from .submission_schema import submissions


router = APIRouter(tags=["classroom"])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Username = Annotated[str, BeforeValidator(lambda value: value.strip().lower() if isinstance(value, str) else value),
                     StringConstraints(pattern=admin.USERNAME.pattern)]
UNNAMED = "Học sinh chưa đặt tên"
NO_STORE = {"Cache-Control": "private, no-store"}


class NewStudent(Input):
    full_name: Name
    username: Username | None = None

    @field_validator("full_name")
    @classmethod
    def single_line(cls, value: str) -> str:
        return " ".join(value.split())


class NewStudents(Input):
    students: list[NewStudent] = Field(min_length=1, max_length=60)

    @field_validator("students")
    @classmethod
    def unique_usernames(cls, items: list[NewStudent]) -> list[NewStudent]:
        chosen = [item.username for item in items if item.username]
        if len(set(chosen)) != len(chosen):
            raise ValueError("Có tên đăng nhập bị trùng trong danh sách")
        return items


class NameInput(Input):
    full_name: Name

    @field_validator("full_name")
    @classmethod
    def single_line(cls, value: str) -> str:
        return " ".join(value.split())


class LockInput(Input):
    locked: bool


class ClassSettings(Input):
    show_leaderboard: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    school_year: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{4}$")

    @field_validator("school_year")
    @classmethod
    def consecutive_years(cls, value: str | None) -> str | None:
        if value is not None:
            start, end = map(int, value.split("-"))
            if end != start + 1:
                raise ValueError("Năm học phải gồm hai năm liên tiếp")
        return value


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def owned_class(class_id: UUID, actor: User, db: Database):
    row = db.execute(select(classes).where(classes.c.id == class_id, classes.c.teacher_id == actor.id)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy lớp")
    return row


def visible_class(class_id: UUID, actor: User, db: Database):
    if actor.role == "teacher":
        return owned_class(class_id, actor, db)
    row = db.execute(select(classes).join(memberships, memberships.c.class_id == classes.c.id).where(
        classes.c.id == class_id, memberships.c.user_id == actor.id,
    )).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Không tìm thấy lớp")
    return row


MEMBER_COLUMNS = (
    memberships.c.user_id, memberships.c.joined_at, student_profiles.c.full_name, student_profiles.c.username,
    student_profiles.c.created_by, student_profiles.c.active,
)


def members_query(class_id: UUID):
    return select(*MEMBER_COLUMNS).select_from(memberships).outerjoin(
        student_profiles, student_profiles.c.user_id == memberships.c.user_id,
    ).where(memberships.c.class_id == class_id)


def class_member(class_id: UUID, user_id: UUID, db: Database):
    row = db.execute(members_query(class_id).where(memberships.c.user_id == user_id)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Học sinh không thuộc lớp này")
    return row


def managed_member(class_id: UUID, user_id: UUID, actor: User, db: Database):
    row = class_member(class_id, user_id, db)
    if row["created_by"] != actor.id:
        raise HTTPException(403, "Chỉ quản lý được tài khoản do thầy/cô tạo. Học sinh tự đăng ký tự đổi mật khẩu.")
    return row


def sort_key(name: str) -> tuple[str, str]:
    """Sắp theo tên (chữ cuối) rồi họ, như sổ điểm."""
    folded = admin.ascii_fold(name).lower()
    return (folded.split()[-1] if folded.split() else "", folded)


def save_name(user_id: UUID, full_name: str, db: Database) -> None:
    changed = db.execute(update(student_profiles).where(student_profiles.c.user_id == user_id)
                         .values(full_name=full_name, updated_at=func.now())).rowcount
    if not changed:
        db.execute(insert(student_profiles).values(user_id=user_id, full_name=full_name))


def remember_name(actor: User, full_name: str | None, db: Database) -> None:
    """Khi học sinh tự vào lớp: lưu họ tên em nhập (hoặc tên trên tài khoản) nếu chưa có tên do giáo viên đặt."""
    profile = db.execute(select(student_profiles).where(student_profiles.c.user_id == actor.id)).mappings().one_or_none()
    name = full_name or actor.name
    if profile is None:
        if name:
            db.execute(insert(student_profiles).values(user_id=actor.id, full_name=name))
    elif full_name and profile["created_by"] is None:
        save_name(actor.id, full_name, db)


def student_view(row, actor: User) -> dict:
    return {
        "user_id": row["user_id"], "full_name": row["full_name"], "username": row["username"],
        "managed": row["created_by"] == actor.id, "active": row["active"] if row["active"] is not None else True,
        "joined_at": aware(row["joined_at"]),
    }


@router.get("/classes/{class_id}/students")
def list_students(class_id: UUID, actor: Teacher, db: Database, response: Response):
    owned_class(class_id, actor, db)
    rows = db.execute(members_query(class_id)).mappings()
    response.headers.update(NO_STORE)
    students = [student_view(row, actor) for row in rows]
    return sorted(students, key=lambda item: sort_key(item["full_name"] or "￿"))


def free_username(base: str, reserved: set[str], db: Database) -> str:
    taken = reserved | set(db.scalars(select(student_profiles.c.username).where(
        student_profiles.c.username.like(f"{base}%"),
    )))
    if base not in taken:
        return base
    number = 2
    while f"{base}{number}" in taken:
        number += 1
    return f"{base}{number}"


@router.post("/classes/{class_id}/students", status_code=201)
def create_students(class_id: UUID, data: NewStudents, actor: Teacher, db: Database, response: Response):
    """Tạo tài khoản cho từng học sinh và thêm vào lớp. Mật khẩu chỉ trả về một lần trong phản hồi này."""
    owned_class(class_id, actor, db)
    run_admin(admin.configuration)
    response.headers.update(NO_STORE)
    explicit = {item.username for item in data.students if item.username}
    taken = set(db.scalars(select(student_profiles.c.username).where(student_profiles.c.username.in_(explicit))))
    reserved: set[str] = set(explicit)
    created, failed = [], []
    stopped: str | None = None
    for item in data.students:
        if stopped:
            failed.append({"full_name": item.full_name, "username": item.username, "error": stopped})
            continue
        if item.username and item.username in taken:
            failed.append({"full_name": item.full_name, "username": item.username, "error": "Tên đăng nhập đã có người dùng"})
            continue
        username = item.username or free_username(admin.suggest_username(item.full_name), reserved, db)
        password = admin.new_password()
        user_id, error = None, None
        for _ in range(1 if item.username else 4):
            reserved.add(username)
            try:
                user_id = admin.create_student(username, password, item.full_name)
                break
            except admin.AdminRejected as rejected:
                error = str(rejected)
                if item.username or "Tên đăng nhập" not in error:
                    break
                username = free_username(admin.suggest_username(item.full_name), reserved, db)
            except admin.AdminUnavailable as unavailable:
                stopped = error = str(unavailable)
                break
        if user_id is None:
            failed.append({"full_name": item.full_name, "username": username, "error": error or "Không tạo được tài khoản"})
            continue
        try:
            with db.begin_nested():
                db.execute(insert(student_profiles).values(
                    user_id=user_id, full_name=item.full_name, username=username, created_by=actor.id,
                ))
                db.execute(insert(memberships).values(class_id=class_id, user_id=user_id))
        except IntegrityError:
            try:
                admin.delete_student(user_id)
            except (admin.AdminRejected, admin.AdminUnavailable):
                pass
            failed.append({"full_name": item.full_name, "username": username, "error": "Tên đăng nhập vừa được dùng, hãy thử lại"})
            continue
        created.append({"user_id": user_id, "full_name": item.full_name, "username": username, "password": password})
    if not created and stopped:
        raise HTTPException(503, stopped)
    return {"created": created, "failed": failed, "email_domain": admin.email_domain()}


@router.patch("/classes/{class_id}/students/{user_id}")
def rename_student(class_id: UUID, user_id: UUID, data: NameInput, actor: Teacher, db: Database):
    owned_class(class_id, actor, db)
    class_member(class_id, user_id, db)
    save_name(user_id, data.full_name, db)
    return student_view(class_member(class_id, user_id, db), actor)


@router.post("/classes/{class_id}/students/{user_id}/password")
def reset_password(class_id: UUID, user_id: UUID, actor: Teacher, db: Database, response: Response):
    owned_class(class_id, actor, db)
    row = managed_member(class_id, user_id, actor, db)
    password = admin.new_password()
    run_admin(admin.set_password, user_id, password)
    response.headers.update(NO_STORE)
    return {"user_id": user_id, "username": row["username"], "password": password}


@router.post("/classes/{class_id}/students/{user_id}/lock")
def lock_student(class_id: UUID, user_id: UUID, data: LockInput, actor: Teacher, db: Database):
    owned_class(class_id, actor, db)
    managed_member(class_id, user_id, actor, db)
    run_admin(admin.set_locked, user_id, data.locked)
    db.execute(update(student_profiles).where(student_profiles.c.user_id == user_id)
               .values(active=not data.locked, updated_at=func.now()))
    return {"user_id": user_id, "active": not data.locked}


@router.delete("/classes/{class_id}/students/{user_id}", status_code=204)
def remove_student(class_id: UUID, user_id: UUID, actor: Teacher, db: Database, delete_account: bool = False):
    """Xoá học sinh khỏi lớp. ``delete_account``: xoá luôn tài khoản do giáo viên tạo khi chưa có bài nộp."""
    owned_class(class_id, actor, db)
    if delete_account:
        managed_member(class_id, user_id, actor, db)
        if db.scalar(select(func.count()).select_from(submissions).where(submissions.c.student_id == user_id)):
            raise HTTPException(409, "Học sinh đã có bài nộp nên không xoá tài khoản được. Hãy khoá tài khoản hoặc chỉ xoá khỏi lớp.")
        others = db.scalar(select(func.count()).select_from(memberships).where(
            memberships.c.user_id == user_id, memberships.c.class_id != class_id,
        ))
        if others:
            raise HTTPException(409, "Học sinh còn ở lớp khác. Hãy xoá khỏi các lớp đó trước.")
    else:
        class_member(class_id, user_id, db)
    db.execute(delete(memberships).where(memberships.c.class_id == class_id, memberships.c.user_id == user_id))
    if delete_account:
        db.execute(delete(student_profiles).where(student_profiles.c.user_id == user_id))
        run_admin(admin.delete_student, user_id)
    return Response(status_code=204)


def run_admin(action, *args) -> None:
    try:
        action(*args)
    except admin.AdminUnavailable as error:
        raise HTTPException(503, str(error)) from error
    except admin.AdminRejected as error:
        raise HTTPException(422, str(error)) from error


@router.patch("/classes/{class_id}")
def update_class(class_id: UUID, data: ClassSettings, actor: Teacher, db: Database):
    row = owned_class(class_id, actor, db)
    values = data.model_dump(exclude_none=True)
    if not values:
        return dict(row)
    return dict(db.execute(update(classes).where(classes.c.id == class_id)
                           .values(**values).returning(classes)).mappings().one())


@router.delete("/classes/{class_id}", status_code=204)
def delete_class(class_id: UUID, actor: Teacher, db: Database):
    """Xoá lớp (học sinh chỉ rời lớp, tài khoản vẫn giữ). Lớp còn bài giao thì phải xoá bài giao trước."""
    from .review_schema import learning_resources

    owned_class(class_id, actor, db)
    if db.scalar(select(func.count()).select_from(assignments).where(assignments.c.class_id == class_id)):
        raise HTTPException(409, "Lớp còn bài giao. Hãy xoá các bài giao của lớp trước.")
    db.execute(delete(learning_resources).where(learning_resources.c.class_id == class_id))
    db.execute(delete(memberships).where(memberships.c.class_id == class_id))
    db.execute(delete(classes).where(classes.c.id == class_id))
    return Response(status_code=204)


@router.get("/me/profile")
def my_profile(actor: Actor, db: Database):
    row = db.execute(select(student_profiles).where(student_profiles.c.user_id == actor.id)).mappings().one_or_none()
    return {
        "full_name": row["full_name"] if row else actor.name, "username": row["username"] if row else None,
        "managed": bool(row and row["created_by"] is not None),
    }


@router.put("/me/profile")
def set_my_name(data: NameInput, actor: Actor, db: Database):
    if actor.role != "student":
        raise HTTPException(403, "Cần quyền học sinh")
    row = db.execute(select(student_profiles).where(student_profiles.c.user_id == actor.id)).mappings().one_or_none()
    if row is not None and row["created_by"] is not None:
        raise HTTPException(403, "Họ tên do thầy/cô đặt. Nhờ thầy/cô sửa nếu bị sai.")
    save_name(actor.id, data.full_name, db)
    return my_profile(actor, db)


# ------------------------------------------------------------------ Bảng xếp hạng và streak


def scored_totals(ids: list[UUID], statuses: dict[UUID, str], db: Database) -> dict[UUID, Decimal]:
    """Điểm cuối của từng bài nộp: bản duyệt mới nhất của giáo viên, nếu chưa duyệt thì điểm máy chấm."""
    totals: dict[UUID, Decimal] = {}
    approved = [item for item in ids if statuses[item] == "approved"]
    graded = [item for item in ids if statuses[item] == "graded"]
    if approved:
        latest = select(review_actions.c.submission_id, func.max(review_actions.c.revision).label("revision")).where(
            review_actions.c.submission_id.in_(approved)).group_by(review_actions.c.submission_id).subquery()
        rows = db.execute(select(review_actions.c.submission_id, review_actions.c.after_result).join(
            latest, (latest.c.submission_id == review_actions.c.submission_id) & (latest.c.revision == review_actions.c.revision),
        ))
        for submission_id, result in rows:
            if result and result.get("total") is not None:
                totals[submission_id] = Decimal(str(result["total"]))
    if graded:
        for submission_id, total in db.execute(select(grading_runs.c.submission_id, grading_runs.c.total).where(
                grading_runs.c.submission_id.in_(graded), grading_runs.c.total.is_not(None))):
            totals[submission_id] = Decimal(str(total))
    return totals


def text(value: Decimal | None) -> str | None:
    return None if value is None else format(value.normalize(), "f")


def standings_for(class_id: UUID, db: Database, clock: datetime) -> dict:
    members = db.execute(members_query(class_id)).mappings().all()
    published = db.execute(select(versions.c.assignment_id, versions.c.snapshot).join(
        assignments, (assignments.c.id == versions.c.assignment_id) & (assignments.c.published_version == versions.c.version_no),
    ).where(assignments.c.class_id == class_id)).all()
    tasks = []
    for assignment_id, raw in published:
        snapshot = Snapshot.model_validate(raw)
        if snapshot.open_at > clock:
            continue
        tasks.append({
            "id": assignment_id, "title": snapshot.title, "open_at": snapshot.open_at, "due_at": snapshot.due_at,
            "allow_late": snapshot.allow_late, "closed": snapshot.due_at < clock,
            "max_score": sum((question.max_score for question in snapshot.questions), Decimal(0)),
        })
    tasks.sort(key=lambda task: (task["due_at"], task["title"]))
    submitted = db.execute(select(
        submissions.c.id, submissions.c.assignment_id, submissions.c.student_id, submissions.c.status, submissions.c.submitted_at,
    ).where(
        submissions.c.assignment_id.in_([task["id"] for task in tasks]),
        submissions.c.submitted_at.is_not(None), submissions.c.status.not_in(("draft", "deleting")),
    )).mappings().all() if tasks else []
    totals = scored_totals([row["id"] for row in submitted], {row["id"]: row["status"] for row in submitted}, db)
    attempts: dict[tuple[UUID, UUID], list] = {}
    for row in submitted:
        attempts.setdefault((row["student_id"], row["assignment_id"]), []).append(row)

    rows = []
    for member in members:
        points, possible, completed, on_time_count, streak, best_streak = Decimal(0), Decimal(0), 0, 0, 0, 0
        cells = {}
        for task in tasks:
            mine = attempts.get((member["user_id"], task["id"]), [])
            scores = [totals[item["id"]] for item in mine if item["id"] in totals]
            first = min((aware(item["submitted_at"]) for item in mine), default=None)
            on_time = first is not None and first <= task["due_at"]
            best = max(scores) if scores else None
            if not mine:
                status = "missing" if task["closed"] else "open"
            else:
                status = "scored" if best is not None else "pending"
            cells[str(task["id"])] = {"score": text(best), "status": status, "late": bool(mine) and not on_time,
                                      "submitted_at": first}
            if best is not None:
                points += best
            if best is not None or task["closed"]:
                possible += task["max_score"]
            if mine:
                completed += 1
            # Chuỗi: nộp đúng hạn thì cộng; quá hạn mà chưa nộp hoặc nộp trễ thì mất chuỗi; bài còn hạn chưa nộp thì chưa tính.
            if on_time:
                on_time_count += 1
                streak += 1
                best_streak = max(best_streak, streak)
            elif task["closed"] or mine:
                streak = 0
        rows.append({
            "user_id": member["user_id"], "full_name": member["full_name"] or UNNAMED,
            "active": member["active"] if member["active"] is not None else True,
            "points": text(points), "possible": text(possible),
            "percent": float(round(points * 100 / possible, 1)) if possible else None,
            "completed": completed, "on_time": on_time_count, "streak": streak, "best_streak": best_streak,
            "cells": cells, "_points": points,
        })
    rows.sort(key=lambda row: (-row["_points"], -(row["percent"] or 0), sort_key(row["full_name"])))
    rank, previous = 0, None
    for index, row in enumerate(rows, start=1):
        key = (row["_points"], row["percent"])
        if key != previous:
            rank, previous = index, key
        row["rank"] = rank
        del row["_points"]
    return {
        "assignments": [{**task, "max_score": text(task["max_score"])} for task in tasks],
        "rows": rows,
    }


@router.get("/classes/{class_id}/standings")
def standings(class_id: UUID, actor: Actor, db: Database, response: Response):
    classroom = visible_class(class_id, actor, db)
    response.headers.update(NO_STORE)
    board = standings_for(class_id, db, now())
    visible = actor.role == "teacher" or classroom["show_leaderboard"]
    if not visible:
        board["rows"] = [{**row, "rank": None} for row in board["rows"] if row["user_id"] == actor.id]
    return {**board, "class": {"id": classroom["id"], "name": classroom["name"], "school_year": classroom["school_year"],
                               "show_leaderboard": classroom["show_leaderboard"]},
            "leaderboard_visible": visible, "me": actor.id if actor.role == "student" else None,
            "generated_at": now()}
