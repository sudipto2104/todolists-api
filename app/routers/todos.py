import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from typing import Optional

from app.database import get_db
from app import models, schemas
from app.auth import get_current_user

logger = logging.getLogger("api.todos")

router = APIRouter(prefix="/todos", tags=["todos"])


@router.post(
    "/",
    response_model=schemas.TodoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a todo",
)
def create_todo(
    todo_in: schemas.TodoCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """
    Create a new todo for the authenticated user.
    owner_id is set server-side from the JWT — never trusted from the client.
    """
    todo = models.Todo(
        title=todo_in.title,
        description=todo_in.description,
        owner_id=current_user.id,
    )
    db.add(todo)
    db.commit()
    db.refresh(todo)
    logger.info(
        f"Todo created | id={todo.id} user={current_user.username!r}"
    )
    return todo


@router.get(
    "/",
    response_model=list[schemas.TodoResponse],
    summary="List todos",
)
def list_todos(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    completed: Optional[bool] = Query(
        None, description="Filter by completion status"
    ),
    limit: int = Query(50, ge=1, le=200, description="Max results"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
):
    """
    List all todos belonging to the authenticated user.
    Supports optional filtering by completion and pagination.
    The owner_id filter ensures strict data isolation — users
    can never see each other's todos.
    """
    query = db.query(models.Todo).filter(
        models.Todo.owner_id == current_user.id
    )

    if completed is not None:
        query = query.filter(models.Todo.completed == completed)

    todos = (
        query
        .order_by(models.Todo.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return todos


@router.patch(
    "/{todo_id}",
    response_model=schemas.TodoResponse,
    summary="Update a todo",
)
def update_todo(
    todo_id: int,
    todo_in: schemas.TodoUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """
    Partially update a todo (toggle completion, edit title/description).

    Returns 404 for both non-existent todos and todos belonging to other users.
    Returning 403 would confirm the resource exists, leaking information
    about other users' data (IDOR prevention).
    """
    todo = db.query(models.Todo).filter(models.Todo.id == todo_id).first()

    # 404 for non-existent todo
    if not todo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Todo not found",
        )

    # 404 (not 403) for ownership mismatch — prevents IDOR enumeration
    if todo.owner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Todo not found",
        )

    # exclude_unset=True: only update fields explicitly provided by client
    # Without this, missing fields would be set to None, wiping existing data
    update_data = todo_in.model_dump(exclude_unset=True)

    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No fields provided to update",
        )

    for field, value in update_data.items():
        setattr(todo, field, value)

    db.commit()
    db.refresh(todo)
    logger.info(
        f"Todo updated | id={todo.id} fields={list(update_data.keys())} "
        f"user={current_user.username!r}"
    )
    return todo
