"""Create users/vehicles: python -m backend.seed --demo | --user NAME --role R [--vehicle V] | --vehicle ID --type T"""
import argparse
import getpass
import secrets
import sys

from backend import db
from backend.auth import hash_password

DEMO_VEHICLES = [("AMB-01", "ambulance"), ("AMB-02", "ambulance"), ("FIRE-01", "fire")]
DEMO_USERS = [("amb01", "responder", "AMB-01"), ("amb02", "responder", "AMB-02"),
              ("fire01", "responder", "FIRE-01"), ("dispatcher", "dispatcher", None)]


def add_vehicle(s, vid, typ, reg=None):
    if s.get(db.Vehicle, vid):
        return False
    s.add(db.Vehicle(vehicle_id=vid, type=typ, registration=reg, status="offline"))
    s.flush()
    return True


def add_user(s, name, role, vehicle, pw):
    if s.query(db.User).filter_by(username=name).first():
        return False
    if role == "responder" and not (vehicle and s.get(db.Vehicle, vehicle)):
        sys.exit(f"responder {name} needs an existing --vehicle")
    s.add(db.User(username=name, password_hash=hash_password(pw), role=role, vehicle_id=vehicle))
    s.flush()
    return True


def main():
    p = argparse.ArgumentParser(prog="python -m backend.seed")
    p.add_argument("--demo", action="store_true")
    p.add_argument("--user")
    p.add_argument("--role", choices=["responder", "dispatcher", "admin"])
    p.add_argument("--vehicle")
    p.add_argument("--type", choices=["ambulance", "fire"])
    p.add_argument("--registration")
    a = p.parse_args()
    db.init_db()
    with db.SessionLocal() as s:
        if a.demo:
            for vid, typ in DEMO_VEHICLES:
                print(f"vehicle {vid}: " + ("created" if add_vehicle(s, vid, typ) else "skipped (exists)"))
            for name, role, vid in DEMO_USERS:
                pw = secrets.token_urlsafe(9)
                made = add_user(s, name, role, vid, pw)
                print(f"user {name} ({role}): created, password {pw}" if made else f"user {name}: skipped (exists)")
        elif a.user:
            if not a.role:
                p.error("--user needs --role")
            pw = getpass.getpass("Password: ")
            if len(pw) < 8:
                sys.exit("password must be at least 8 characters")
            print(f"user {a.user}: " + ("created" if add_user(s, a.user, a.role, a.vehicle, pw) else "skipped (exists)"))
        elif a.vehicle:
            if not a.type:
                p.error("--vehicle needs --type")
            print(f"vehicle {a.vehicle}: " + ("created" if add_vehicle(s, a.vehicle, a.type, a.registration) else "skipped (exists)"))
        else:
            p.error("nothing to do")
        s.commit()


if __name__ == "__main__":
    main()
