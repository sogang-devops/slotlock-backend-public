"""초기 공간 데이터 생성 검증."""
from app.models.space import Space, SpaceOperatingHours, SpaceType
from app.scripts.seed import seed_spaces
from sqlalchemy import text


def clear_spaces(db):
    db.execute(text("TRUNCATE reservations, spaces RESTART IDENTITY CASCADE"))
    db.commit()


def test_initial_spaces_include_study_rooms_and_individual_seats(db):
    clear_spaces(db)

    seed_spaces(db)

    study_rooms = db.query(Space).filter(Space.space_type == SpaceType.STUDY_ROOM).all()
    seats = db.query(Space).filter(Space.space_type == SpaceType.SEAT).all()

    assert len(study_rooms) == 8
    assert all(space.capacity == 10 for space in study_rooms)
    assert len(seats) == 1100
    assert all(space.capacity == 1 for space in seats)
    assert db.query(SpaceOperatingHours).count() == 1108 * 7


def test_initial_space_seed_is_idempotent(db):
    clear_spaces(db)

    seed_spaces(db)
    seed_spaces(db)

    assert db.query(Space).count() == 1108
