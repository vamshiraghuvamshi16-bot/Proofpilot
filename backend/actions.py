"""The kinds of action ProofPilot can take. To add a new kind, add one class here."""
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

PRODUCTS = {"keyboard": ("Mechanical keyboard", 2200), "mouse": ("Wireless mouse", 900), "webcam": ("HD webcam", 3100)}

Short = Annotated[str, Field(min_length=1, max_length=200)]
Clock = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    def problem(self):
        """A reason this goal can never be met, or None."""
        return None

    def corrupted(self):
        """The same action with one wrong detail, for the chaos simulator."""
        raise NotImplementedError


class Scheduled(Action):
    title: Short
    date: date
    time: Clock

    def corrupted(self):
        later = datetime.combine(self.date, time.fromisoformat(self.time)) + timedelta(hours=1)
        return {**self.model_dump(mode="json"), "time": later.strftime("%H:%M")}


class Meeting(Scheduled):
    kind: Literal["meeting"]
    duration_minutes: int = Field(ge=5, le=720)
    attendees: str = Field(default="", max_length=500)


class Reminder(Scheduled):
    kind: Literal["reminder"]


class Text(Action):
    body: str = Field(min_length=1, max_length=20_000)

    def corrupted(self):
        return {**self.model_dump(mode="json"), "body": self.body[:len(self.body) // 2]}


class Message(Text):
    kind: Literal["message"]
    to: Short
    subject: str = Field(default="", max_length=200)


class Document(Text):
    kind: Literal["document"]
    title: Short


class Order(Action):
    kind: Literal["order"]
    product: Literal["keyboard", "mouse", "webcam"]
    quantity: int = Field(ge=1, le=50)
    budget: int = Field(ge=1, le=10_000_000)

    def problem(self):
        total = PRODUCTS[self.product][1] * self.quantity
        return f"The total is {total} rupees, which is over the budget of {self.budget}." if total > self.budget else None

    def corrupted(self):
        return {**self.model_dump(mode="json"), "quantity": self.quantity + 1}


Goal = Annotated[Union[Meeting, Reminder, Message, Document, Order], Field(discriminator="kind")]
read_goal = TypeAdapter(Goal).validate_python

NAMES = {"meeting": "Meeting", "reminder": "Reminder", "message": "Message draft", "document": "Document", "order": "Order"}


def details(goal):
    """The goal as label and value pairs, for the user to check."""
    data = goal.model_dump(mode="json")
    rows = [("Action", NAMES[data.pop("kind")])]
    for field, value in data.items():
        if value == "":
            continue
        if field == "date":
            value = goal.date.strftime("%A, %d %B %Y")
        elif field == "product":
            value = PRODUCTS[value][0]
        elif field == "budget":
            rows.append(("Total price", f"₹{PRODUCTS[goal.product][1] * goal.quantity:,}"))
            value = f"₹{value:,}"
        rows.append((field.replace("_", " ").capitalize(), str(value)))
    return [{"label": label, "value": value} for label, value in rows]


def summary(data):
    """One short line for the timeline."""
    kind = NAMES[data["kind"]]
    if data["kind"] == "order":
        return f"{kind}: {data['quantity']} x {data['product']}, budget ₹{data['budget']:,}"
    if data["kind"] in ("meeting", "reminder"):
        return f"{kind}: {data['title']}, {data['date']} at {data['time']}"
    return f"{kind}: {data.get('title') or 'to ' + data['to']}, {len(data['body'])} characters"


SAMPLES = [
    {"kind": "order", "product": "keyboard", "quantity": 2, "budget": 5000},
    {"kind": "meeting", "title": "Project review", "date": "2027-01-04", "time": "16:00", "duration_minutes": 30, "attendees": "Asha"},
    {"kind": "reminder", "title": "Submit the form", "date": "2027-01-05", "time": "23:30"},
    {"kind": "message", "to": "Asha", "subject": "Update", "body": "The demo is ready."},
    {"kind": "document", "title": "Notes", "body": "ProofPilot checks before it retries."},
]
