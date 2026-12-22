"""Provision membership tables before API replicas start."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database import Base, engine
from institution_routes import Registration, Membership, Attempt

if __name__ == "__main__":
    Base.metadata.create_all(bind=engine, tables=[
        Registration.__table__, Membership.__table__, Attempt.__table__
    ], checkfirst=True)
