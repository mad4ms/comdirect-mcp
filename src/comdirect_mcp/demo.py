"""
Demo mode: a client with synthetic data of a fictitious customer, for demos and trying the server without a
comdirect account. No credentials, no TAN, no network.

The data is deterministic (fixed seed) and relative to today, so "last month" always has bookings. Names, IBANs
(check digits 00) and amounts are invented; ISINs and WKNs of the securities are real, their prices are not.
"""

import calendar
import io
import random
import threading
import tomllib
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .auth import TanChallenge
from .categories import parse_rules
from .client import transaction_filter
from .domain.models import (
    Account,
    AccountHolder,
    Card,
    Depot,
    DepotBalance,
    DepotPosition,
    DepotTransaction,
    Document,
    Execution,
    FundDetails,
    Instrument,
    Order,
    OrderDimensions,
    OrderTypeDetails,
    ProductBalance,
    Transaction,
    Venue,
    WealthOverview,
)
from .exceptions import AuthenticationError, DataError, TransactionFilterError

DEMO_ENV = "COMDIRECT_MCP_DEMO"
DEMO_LABEL = "(Demo)"
SEED = 20261013

HOLDER = "Max Mustermann"
GIRO_ID = "demo-giro"
TAGESGELD_ID = "demo-tagesgeld"
DEPOT_ID = "demo-depot"
CARD_ID = "demo-visa"
CLIENT_ID = "demo-client"
GIRO_IBAN = "DE00200411110123456700"
TAGESGELD_IBAN = "DE00200411110123456701"
BIC = "COBADEHDXXX"
PAYPAL = "PayPal Europe S.a.r.l. et Cie S.C.A"

DEMO_CATEGORIES = """\
[[rule]]
category = "Einkommen"
counterparty = ["Muster Software", "Finanzamt"]
direction = "in"

[[rule]]
category = "Wohnen"
counterparty = ["Hausverwaltung", "Stadtwerke", "Beitragsservice"]

[[rule]]
category = "Lebensmittel"
counterparty = ["REWE", "EDEKA"]

[[rule]]
category = "Mobilität"
counterparty = ["ARAL", "Shell"]

[[rule]]
category = "Versicherungen"
counterparty = ["HUK-COBURG"]

[[rule]]
category = "Abos und Freizeit"
counterparty = ["Netflix", "Spotify", "Disney", "FitX", "Telekom"]

[[rule]]
category = "Sparen und Anlegen"
counterparty = ["Sparplan"]

[[rule]]
category = "Kreditkarte"
counterparty = ["Visa"]

[[rule]]
category = "Shopping"
counterparty = ["MediaMarkt", "Amazon"]

[[rule]]
category = "Gesundheit"
counterparty = ["Zahnarzt"]

[[rule]]
category = "Reisen"
counterparty = ["Booking.com"]

[[rule]]
category = "Kapitalerträge"
purpose = ["Dividende", "Zinsen"]
"""

DEMO_CATEGORY_RULES = parse_rules(tomllib.loads(DEMO_CATEGORIES))

CENT = Decimal("0.01")


def _money(value: float | Decimal | str) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _iban(number: int) -> str:
    return f"DE00{100000000000000000 + number:018d}"


def _weekday(day: date) -> date:
    """Moves a booking on a weekend to the following Monday."""
    return day + timedelta(days=(7 - day.weekday()) % 7) if day.weekday() >= 5 else day


def _month_day(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _months(first: date, last: date) -> Iterator[tuple[int, int]]:
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        yield year, month
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


@dataclass(frozen=True)
class _Security:
    name: str
    isin: str
    wkn: str
    mnemonic: str
    type: str
    quantity: Decimal
    price: Decimal
    purchase_price: Decimal
    total_expense_ratio: Decimal | None = None
    investment_category: str | None = None

    @property
    def instrument_id(self) -> str:
        return f"demo-{self.wkn}"


SECURITIES = (
    _Security(
        "iShares Core MSCI World UCITS ETF USD (Acc)",
        "IE00B4L5Y983",
        "A0RPWH",
        "EUNL",
        "ETF",
        Decimal("214.316"),
        Decimal("108.42"),
        Decimal("84.10"),
        Decimal("0.20"),
        "Aktienfonds Welt",
    ),
    _Security(
        "iShares Core MSCI EM IMI UCITS ETF USD (Acc)",
        "IE00BKM4GZ66",
        "A111X9",
        "IS3N",
        "ETF",
        Decimal("160.552"),
        Decimal("35.18"),
        Decimal("29.70"),
        Decimal("0.18"),
        "Aktienfonds Schwellenländer",
    ),
    _Security(
        "Allianz SE", "DE0008404005", "840400", "ALV", "SHARE", Decimal("30"), Decimal("352.10"), Decimal("248.00")
    ),
    _Security(
        "Apple Inc.", "US0378331005", "865985", "APC", "SHARE", Decimal("25"), Decimal("212.40"), Decimal("148.20")
    ),
    _Security("SAP SE", "DE0007164600", "716460", "SAP", "SHARE", Decimal("18"), Decimal("238.60"), Decimal("182.50")),
    _Security(
        "DWS Top Dividende LD",
        "DE0009848119",
        "984811",
        "DWSD",
        "FUND",
        Decimal("42.118"),
        Decimal("141.35"),
        Decimal("128.90"),
        Decimal("1.45"),
        "Aktienfonds Welt Dividende",
    ),
)

VENUES = (
    Venue(
        id="demo-venue-xetra",
        name="Xetra",
        country="DE",
        type="EXCHANGE",
        currencies=("EUR",),
        sides=("BUY", "SELL"),
        validity_types=("GFD", "GTD"),
        order_types=(
            ("MARKET", OrderTypeDetails()),
            ("LIMIT", OrderTypeDetails(limit_extensions=("IOC", "FOK"))),
            ("STOP_MARKET", OrderTypeDetails()),
        ),
    ),
    Venue(
        id="demo-venue-tradegate",
        name="Tradegate",
        country="DE",
        type="EXCHANGE",
        currencies=("EUR",),
        sides=("BUY", "SELL"),
        validity_types=("GFD", "GTD"),
        order_types=(("MARKET", OrderTypeDetails()), ("LIMIT", OrderTypeDetails())),
    ),
    Venue(
        id="demo-venue-ls",
        name="Lang & Schwarz Exchange",
        country="DE",
        type="OFF",
        currencies=("EUR",),
        sides=("BUY", "SELL"),
        validity_types=("GFD",),
        order_types=(("QUOTE", OrderTypeDetails()), ("LIMIT", OrderTypeDetails())),
    ),
)


@dataclass(frozen=True)
class _DemoDocument:
    document: Document
    lines: tuple[str, ...]


def _pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[list[str]]) -> bytes:
    """A small text-only PDF (Helvetica, WinAnsi encoding) with one list of lines per page."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        }
    )
    for lines in pages:
        page = writer.add_blank_page(width=595, height=842)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        body = "".join(f"({_pdf_text(line)}) Tj T*\n" for line in lines)
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 10 Tf 14 TL 50 790 Td\n{body}ET".encode("cp1252", errors="replace"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def _de(amount: Decimal) -> str:
    """German amount format: 1.234,56"""
    return f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


class DemoComdirectClient:
    """
    Drop-in replacement for `ComdirectClient` with synthetic data. Same public methods and signatures; returns the
    same domain models. Login succeeds at once, without TAN.
    """

    def __init__(self, today: date | None = None):
        self._today = today or date.today()
        self._logged_in = False
        self._lock = threading.Lock()
        self._read_documents: set[str] = set()
        self._build()

    # --------- Session ---------

    @property
    def is_logged_in(self) -> bool:
        return self._logged_in

    def login(self):
        """Logs in at once; the demo needs no TAN."""
        self._logged_in = True

    def start_login(self, tan_type: str | None = None) -> TanChallenge:
        """Returns a dummy push TAN challenge; nothing is sent."""
        return TanChallenge(id="demo-challenge", typ="P_TAN_PUSH", session_id="demo-session")

    def push_status(self, challenge: TanChallenge) -> str | None:
        return "AUTHENTICATED"

    def complete_login(self, challenge: TanChallenge, tan: str = ""):
        self._logged_in = True

    def refresh_token(self):
        self._require_login()

    def clear_cache(self):
        pass

    def logout(self):
        self._logged_in = False

    def _require_login(self):
        if not self._logged_in:
            raise AuthenticationError("Not logged in (demo). Call login() first.")

    # --------- Accounts and transactions ---------

    def list_accounts(self) -> list[Account]:
        self._require_login()
        return list(self._accounts.values())

    def get_account_balance(self, account_id: str) -> Account:
        self._require_login()
        return self._account(account_id)

    def list_transactions(
        self,
        account_id: str,
        with_account: bool = False,
        paging_first: int = 0,
        transaction_state: str | None = None,
        transaction_direction: str | None = None,
        min_booking_date: str | None = None,
        max_booking_date: str | None = None,
    ) -> list[Transaction]:
        return list(
            self.iter_all_transactions(
                account_id=account_id,
                with_account=with_account,
                paging_first=paging_first,
                transaction_state=transaction_state,
                transaction_direction=transaction_direction,
                min_booking_date=min_booking_date,
                max_booking_date=max_booking_date,
            )
        )

    def iter_all_transactions(
        self,
        account_id: str,
        with_account: bool = False,
        paging_first: int = 0,
        transaction_state: str | None = "BOOKED",
        transaction_direction: str | None = None,
        min_booking_date: str | None = None,
        max_booking_date: str | None = None,
    ) -> Iterator[Transaction]:
        self._require_login()
        matches, _ = transaction_filter(transaction_state, transaction_direction, min_booking_date, max_booking_date)
        self._account(account_id)
        transactions = self._transactions[account_id]
        if transaction_state == "NOTBOOKED":
            selected = [tx for tx in transactions if tx.booking_status == "NOTBOOKED"]
        elif transaction_state in (None, "BOOKED"):
            selected = [tx for tx in transactions if tx.booking_status == "BOOKED"][paging_first or 0 :]
        else:
            selected = []
        yield from filter(matches, selected)

    def list_cards(self) -> list[Card]:
        self._require_login()
        return [self._card]

    def get_wealth_overview(self) -> WealthOverview:
        self._require_login()
        return self._wealth

    # --------- Securities ---------

    def get_instrument(
        self, identifier: str, verbose: bool = False, include_order_dimensions: bool = False
    ) -> Instrument:
        self._require_login()
        security = self._security(identifier)
        fund = None
        if verbose and security.total_expense_ratio is not None:
            fund = FundDetails(
                status="ACTIVE",
                currency="EUR",
                investment_category=security.investment_category,
                total_expense_ratio=security.total_expense_ratio,
                regular_issue_surcharge=Decimal("5.00") if security.type == "FUND" else None,
                morningstar_rating="4" if security.type == "ETF" else "3",
            )
        return Instrument(
            id=security.instrument_id,
            name=security.name,
            short_name=security.name.split(" UCITS")[0],
            isin=security.isin,
            wkn=security.wkn,
            mnemonic=security.mnemonic,
            type=security.type,
            currency="EUR",
            notation="pieces",
            priips_relevant=security.type != "SHARE" if verbose else None,
            kid_available=security.type != "SHARE" if verbose else None,
            fund=fund,
            order_dimensions=OrderDimensions(venues=VENUES) if include_order_dimensions else None,
        )

    def get_order_dimensions(
        self, identifier: str, venue_id: str | None = None, side: str | None = None, order_type: str | None = None
    ) -> OrderDimensions:
        self._require_login()
        self._security(identifier)
        venues = tuple(
            venue
            for venue in VENUES
            if (venue_id is None or venue.id == venue_id)
            and (side is None or side in (venue.sides or ()))
            and (order_type is None or order_type in dict(venue.order_types or ()))
        )
        return OrderDimensions(venues=venues)

    def list_orders(
        self,
        depot_id: str,
        status: str | None = None,
        side: str | None = None,
        order_type: str | None = None,
        venue_id: str | None = None,
    ) -> list[Order]:
        self._require_login()
        self._depot_check(depot_id)
        return [
            order
            for order in self._orders
            if (status is None or order.status == status)
            and (side is None or order.side == side)
            and (order_type is None or order.type == order_type)
            and (venue_id is None or order.venue_id == venue_id)
        ]

    def get_order(self, order_id: str) -> Order:
        self._require_login()
        for order in self._orders:
            if order.id == order_id:
                return order
        raise DataError("Order not found (demo). Use an id from `list_orders`.")

    def list_depot_transactions(
        self,
        depot_id: str,
        isin: str | None = None,
        min_booking_date: date | None = None,
        max_booking_date: date | None = None,
    ) -> list[DepotTransaction]:
        self._require_login()
        self._depot_check(depot_id)
        if min_booking_date and max_booking_date and min_booking_date > max_booking_date:
            raise TransactionFilterError("min_booking_date must be on or before max_booking_date.")
        return [
            tx
            for tx in self._depot_transactions
            if (isin is None or tx.isin == isin)
            and tx.booking_date is not None
            and (min_booking_date is None or tx.booking_date >= min_booking_date)
            and (max_booking_date is None or tx.booking_date <= max_booking_date)
        ]

    def list_depots(self) -> list[Depot]:
        self._require_login()
        return [Depot(id=DEPOT_ID, display_id="0123456700", client_id=CLIENT_ID)]

    def get_depot_positions(self, depot_id: str) -> tuple[DepotBalance, list[DepotPosition]]:
        self._require_login()
        self._depot_check(depot_id)
        return self._depot_balance, list(self._positions)

    def get_depot_position(self, depot_id: str, position_id: str) -> DepotPosition:
        self._require_login()
        self._depot_check(depot_id)
        for position in self._positions:
            if position.position_id == position_id:
                return position
        raise DataError("Position lookup did not return exactly one match. Refresh `get_depot_positions`.")

    # --------- Postbox ---------

    def list_documents(self, paging_first=0, paging_count=1000) -> list[Document]:
        self._require_login()
        with self._lock:
            read = set(self._read_documents)
        documents = [
            replace(d.document, already_read=True) if d.document.id in read else d.document
            for d in self._documents.values()
        ]
        return documents[paging_first : paging_first + paging_count]

    def download_document(self, document_id: str, mime_type: str) -> bytes:
        self._require_login()
        demo = self._document(document_id)
        with self._lock:
            self._read_documents.add(document_id)
        if demo.document.mime_type == "text/html":
            return self._html(demo).encode()
        if mime_type != demo.document.mime_type:
            raise DataError(f"Document is {demo.document.mime_type}, not {mime_type} (demo).")
        return make_pdf([list(demo.lines[i : i + 50]) for i in range(0, len(demo.lines), 50)])

    def get_document_cover(self, document_id: str) -> bytes:
        self._require_login()
        demo = self._document(document_id)
        return (
            f"<html><body><h2>{demo.document.name}</h2><p>Ihr Dokument vom {demo.document.date_creation} liegt im "
            f"Postfach bereit.</p><p>comdirect Demo-Postfach, keine echten Daten.</p></body></html>"
        ).encode()

    # --------- Lookups ---------

    def _account(self, account_id: str) -> Account:
        if account_id not in self._accounts:
            raise DataError("Unknown account (demo). Use an id from `list_accounts`.")
        return self._accounts[account_id]

    def _depot_check(self, depot_id: str):
        if depot_id != DEPOT_ID:
            raise DataError("Unknown depot (demo). Use an id from `list_depots`.")

    def _security(self, identifier: str) -> _Security:
        for security in SECURITIES:
            if identifier.upper() in (security.isin, security.wkn) or identifier == security.mnemonic:
                return security
        raise DataError("Instrument lookup did not return exactly one match. Use a WKN or ISIN.")

    def _document(self, document_id: str) -> _DemoDocument:
        if document_id not in self._documents:
            raise DataError("Document not found (demo). Use an id from `list_documents`.")
        return self._documents[document_id]

    @staticmethod
    def _html(demo: _DemoDocument) -> str:
        paragraphs = "".join(f"<p>{line}</p>" for line in demo.lines)
        return f"<html><body><h1>{demo.document.name}</h1>{paragraphs}</body></html>"

    # --------- Data ---------

    def _build(self):
        rng = random.Random(SEED)
        today = self._today
        start = today - timedelta(days=180)
        giro: list[Transaction] = []
        tagesgeld: list[Transaction] = []
        counterparty_ibans: dict[str, str] = {}

        def holder(name: str, iban: str | None = None) -> AccountHolder:
            if iban is None:
                iban = counterparty_ibans.setdefault(name, _iban(len(counterparty_ibans) + 1))
            return AccountHolder(holder_name=name, iban=iban, bic=None)

        def book(
            target: list[Transaction],
            account_id: str,
            day: date,
            amount: Decimal | str | float,
            name: str,
            purpose: str,
            type_: str,
            other: AccountHolder | None = None,
            via: str | None = None,
            merchant: str | None = None,
            mandate: bool = False,
            pending: bool = False,
        ):
            if not pending and not start <= day <= today:
                return
            value = _money(amount)
            party = other or holder(name)
            counterparty = AccountHolder(holder_name=merchant, iban=party.iban, bic=None) if merchant else party
            reference = f"DEMO{len(target) + 1:06d}{account_id[-3:].upper()}"
            target.append(
                Transaction(
                    account_id=account_id,
                    booking_date=None if pending else day,
                    amount=value,
                    currency="EUR",
                    purpose=purpose,
                    type=type_,
                    reference=reference,
                    booking_status="NOTBOOKED" if pending else "BOOKED",
                    valuta_date=day.isoformat(),
                    direct_debit_creditor_id=f"DE00ZZZ{zlib.crc32(name.encode()) % 10**11:011d}" if mandate else None,
                    direct_debit_mandate_id=f"MANDAT-{len(name):02d}{name[:3].upper()}" if mandate else None,
                    end_to_end_reference=reference if mandate else None,
                    new_transaction=day >= today - timedelta(days=3),
                    remitter=party if value > 0 else None,
                    creditor=party if value < 0 else None,
                    counterparty=counterparty,
                    direction="in" if value > 0 else "out",
                    purpose_raw=purpose,
                    via=via,
                )
            )

        me_giro = AccountHolder(holder_name=HOLDER, iban=GIRO_IBAN, bic=BIC)
        me_tagesgeld = AccountHolder(holder_name=HOLDER, iban=TAGESGELD_IBAN, bic=BIC)
        netflix_raise = today - timedelta(days=62)
        disney_end = today - timedelta(days=85)

        def monthly(year: int, month: int, day: int) -> date:
            return _weekday(_month_day(year, month, day))

        for year, month in _months(start - timedelta(days=31), today):
            label = f"{month:02d}/{year}"
            for day_of_month, amount, name, purpose, type_ in (
                (
                    1,
                    -1150,
                    "Hausverwaltung Sonnenhof GmbH",
                    f"Miete {label} Musterweg 12, 3. OG links",
                    "STANDING_ORDER",
                ),
                (2, -200, "comdirect Wertpapier-Sparplan", f"Sparplan {label} Depot 0123456700", "SECURITIES"),
                (22, -rng.randint(18000, 42000) / 100, "comdirect Visa-Abrechnung", f"Visa {label}", "DIRECT_DEBIT"),
                (27, 3250, "Muster Software GmbH", f"Lohn/Gehalt {label}", "TRANSFER"),
            ):
                book(giro, GIRO_ID, monthly(year, month, day_of_month), amount, name, purpose, type_)
            for day_of_month, amount, name, purpose in (
                (3, -85, "Stadtwerke Musterstadt", f"Abschlag Strom/Gas {label} Vertrag 4711"),
                (8, -39.95, "Telekom Deutschland GmbH", f"Kundenkonto 0815 Rechnung {label}"),
                (10, -48.90, "HUK-COBURG", "Kfz-Versicherung MU-ST 123 Beitrag"),
                (17, -24.99, "FitX Deutschland GmbH", f"Mitgliedsbeitrag {label}"),
            ):
                book(
                    giro,
                    GIRO_ID,
                    monthly(year, month, day_of_month),
                    amount,
                    name,
                    purpose,
                    "DIRECT_DEBIT",
                    mandate=True,
                )
            book(
                giro,
                GIRO_ID,
                monthly(year, month, 5),
                -10.99,
                PAYPAL,
                "PP.4711.PP . Spotify AB, Ihr Einkauf bei Spotify AB",
                "DIRECT_DEBIT",
                via="PayPal",
                merchant="Spotify AB",
                mandate=True,
            )
            netflix_day = monthly(year, month, 15)
            netflix_price = -15.99 if netflix_day >= netflix_raise else -13.99
            book(
                giro,
                GIRO_ID,
                netflix_day,
                netflix_price,
                "Netflix International B.V.",
                "Netflix Monatsabo",
                "DIRECT_DEBIT",
                mandate=True,
            )
            disney_day = monthly(year, month, 20)
            if disney_day <= disney_end:
                book(
                    giro, GIRO_ID, disney_day, -9.99, "Disney Plus", "Disney+ Monatsabo", "DIRECT_DEBIT", mandate=True
                )
            # Standing order to the own Tagesgeld account: an internal transfer on both sides.
            book(
                giro,
                GIRO_ID,
                monthly(year, month, 1),
                -300,
                HOLDER,
                "Sparen Übertrag Tagesgeld",
                "STANDING_ORDER",
                other=me_tagesgeld,
            )
            book(
                tagesgeld,
                TAGESGELD_ID,
                monthly(year, month, 1),
                300,
                HOLDER,
                "Sparen Übertrag Tagesgeld",
                "TRANSFER",
                other=me_giro,
            )
            if month in (1, 4, 7, 10):
                book(
                    giro,
                    GIRO_ID,
                    monthly(year, month, 1),
                    -55.08,
                    "ARD ZDF Deutschlandradio Beitragsservice",
                    "Rundfunkbeitrag Quartal",
                    "DIRECT_DEBIT",
                    mandate=True,
                )
            if month in (3, 6, 9, 12):
                book(
                    tagesgeld,
                    TAGESGELD_ID,
                    _month_day(year, month, 31),
                    rng.randint(2800, 3600) / 100,
                    "comdirect bank AG",
                    f"Zinsen Quartal {label}",
                    "INTEREST",
                )

        day = start
        while day <= today:
            weekday = day.weekday()
            if weekday == 5 or (weekday == 2 and rng.random() < 0.6):
                store = "REWE Markt GmbH" if weekday == 5 else "EDEKA Center Musterstadt"
                book(
                    giro,
                    GIRO_ID,
                    day,
                    -rng.randint(1800, 9600) / 100,
                    store,
                    f"{store.split()[0]} SAGT DANKE girocard {day:%d.%m}",
                    "CARD_TRANSACTION",
                )
            day += timedelta(days=1)
        day = start + timedelta(days=rng.randint(2, 6))
        while day <= today:
            book(
                giro,
                GIRO_ID,
                day,
                -rng.randint(5200, 8200) / 100,
                "ARAL Tankstelle Musterstadt",
                f"ARAL girocard {day:%d.%m}",
                "CARD_TRANSACTION",
            )
            day += timedelta(days=rng.randint(9, 16))

        for days_ago, amount, name, purpose, type_, merchant in (
            (163, 462.00, "Allianz SE", "Dividende Allianz SE 30 Stk", "TRANSFER", None),
            (128, -740.00, "Booking.com", "Booking.com Hotel Gardasee Reservierung 3812", "DIRECT_DEBIT", None),
            (113, -62.40, "Shell Station Autobahn", "Shell girocard", "CARD_TRANSACTION", None),
            (109, -180.00, "Zahnarztpraxis Dr. Weiß", "Rechnung 2026-0815 Prophylaxe", "TRANSFER", None),
            (74, 612.40, "Finanzamt Musterstadt", "Steuererstattung 2025 StNr 123/456/78901", "TRANSFER", None),
            (66, -71.15, "Shell Station Autobahn", "Shell girocard", "CARD_TRANSACTION", None),
            (52, -499.00, "MediaMarkt Musterstadt", "MediaMarkt girocard Fernseher", "CARD_TRANSACTION", None),
            (33, -129.99, PAYPAL, "PP.4711.PP . Ihr Einkauf bei Amazon EU S.a.r.l.", "DIRECT_DEBIT", "Amazon EU"),
        ):
            day = _weekday(today - timedelta(days=days_ago))
            via = "PayPal" if merchant else None
            book(giro, GIRO_ID, day, amount, name, purpose, type_, via=via, merchant=merchant)
        book(
            giro,
            GIRO_ID,
            today,
            -37.82,
            "REWE Markt GmbH",
            "REWE SAGT DANKE girocard",
            "CARD_TRANSACTION",
            pending=True,
        )

        def newest_first(transactions: list[Transaction]) -> list[Transaction]:
            pending = [tx for tx in transactions if tx.booking_date is None]
            booked = sorted(
                (tx for tx in transactions if tx.booking_date is not None),
                key=lambda tx: tx.booking_date or today,
                reverse=True,
            )
            return pending + booked

        self._transactions = {GIRO_ID: newest_first(giro), TAGESGELD_ID: newest_first(tagesgeld)}

        giro_balance = Decimal("2150.00") + sum(
            (tx.amount or Decimal(0) for tx in giro if tx.booking_date), Decimal(0)
        )
        giro_pending = sum((tx.amount or Decimal(0) for tx in giro if tx.booking_date is None), Decimal(0))
        tagesgeld_balance = Decimal("10200.00") + sum((tx.amount or Decimal(0) for tx in tagesgeld), Decimal(0))
        credit_limit = Decimal("1000.00")
        self._accounts = {
            GIRO_ID: Account(
                id=GIRO_ID,
                currency="EUR",
                balance=giro_balance,
                available=giro_balance + credit_limit + giro_pending,
                type="CA",
                type_name=f"Girokonto {DEMO_LABEL}",
                display_id="0123456700",
                iban=GIRO_IBAN,
                credit_limit=credit_limit,
            ),
            TAGESGELD_ID: Account(
                id=TAGESGELD_ID,
                currency="EUR",
                balance=tagesgeld_balance,
                available=tagesgeld_balance,
                type="DAS",
                type_name=f"Tagesgeld PLUS-Konto {DEMO_LABEL}",
                display_id="0123456701",
                iban=TAGESGELD_IBAN,
            ),
        }

        card_balance = Decimal("-310.45")
        card_limit = Decimal("2000.00")
        self._card = Card(
            id=CARD_ID,
            type="VISA_CREDIT",
            type_name=f"Visa-Karte {DEMO_LABEL}",
            number_suffix="4242",
            status="ACTIVE",
            balance=card_balance,
            available=card_limit + card_balance,
            limit=card_limit,
            currency="EUR",
        )

        self._build_depot(rng)

        products = (
            *(
                ProductBalance(
                    id=account.id,
                    type="ACCOUNT",
                    type_name=account.type_name,
                    display_id=account.display_id,
                    balance=account.balance,
                    currency="EUR",
                    available=account.available,
                    available_currency="EUR",
                    target_client_id=CLIENT_ID,
                )
                for account in self._accounts.values()
            ),
            ProductBalance(
                id=DEPOT_ID,
                type="DEPOT",
                type_name=f"Depot {DEMO_LABEL}",
                display_id="0123456700",
                balance=self._depot_balance.current_value,
                currency="EUR",
                target_client_id=CLIENT_ID,
            ),
            ProductBalance(
                id=CARD_ID,
                type="CARD",
                type_name=self._card.type_name,
                display_id="4242",
                balance=card_balance,
                currency="EUR",
                available=self._card.available,
                available_currency="EUR",
                target_client_id=CLIENT_ID,
            ),
        )
        self._wealth = WealthOverview(
            products=products,
            total_balance_eur=sum((p.balance or Decimal(0) for p in products), Decimal(0)),
            total_available_eur=sum((p.available or Decimal(0) for p in products), Decimal(0)),
            reported_count=len(products),
        )

        self._build_documents()

    def _build_depot(self, rng: random.Random):
        today = self._today
        positions = []
        for number, security in enumerate(SECURITIES, start=1):
            current = _money(security.quantity * security.price)
            purchase = _money(security.quantity * security.purchase_price)
            change = Decimal(rng.randint(-150, 150)) / 10000
            prev_day = _money(current / (1 + change))
            positions.append(
                DepotPosition(
                    depot_id=DEPOT_ID,
                    position_id=f"demo-pos-{number}",
                    wkn=security.wkn,
                    quantity=security.quantity,
                    quantity_unit="pieces",
                    current_value=current,
                    current_value_currency="EUR",
                    purchase_value=purchase,
                    purchase_value_currency="EUR",
                    profit_loss_purchase_abs=current - purchase,
                    profit_loss_purchase_rel=f"{(current - purchase) / purchase * 100:.2f}",
                    profit_loss_prev_day_abs=current - prev_day,
                    profit_loss_prev_day_rel=f"{(current - prev_day) / prev_day * 100:.2f}",
                    instrument_name=security.name,
                    isin=security.isin,
                )
            )
        self._positions = tuple(positions)
        current = sum((p.current_value or Decimal(0) for p in positions), Decimal(0))
        purchase = sum((p.purchase_value or Decimal(0) for p in positions), Decimal(0))
        prev_day = current - sum((p.profit_loss_prev_day_abs or Decimal(0) for p in positions), Decimal(0))
        self._depot_balance = DepotBalance(
            depot_id=DEPOT_ID,
            date_last_update=(today - timedelta(days=1)).isoformat(),
            current_value=current,
            current_value_currency="EUR",
            purchase_value=purchase,
            purchase_value_currency="EUR",
            prev_day_value=prev_day,
            prev_day_value_currency="EUR",
            profit_loss_purchase_abs=current - purchase,
            profit_loss_purchase_rel=f"{(current - purchase) / purchase * 100:.2f}",
            profit_loss_prev_day_abs=current - prev_day,
            profit_loss_prev_day_rel=f"{(current - prev_day) / prev_day * 100:.2f}",
        )

        world, emerging, _, apple, sap, _ = SECURITIES
        movements: list[DepotTransaction] = []

        def movement(day: date, security: _Security, value: Decimal, price: Decimal, type_: str = "BUY"):
            quantity = (value / price).quantize(Decimal("0.001"))
            movements.append(
                DepotTransaction(
                    depot_id=DEPOT_ID,
                    transaction_id=f"demo-mov-{len(movements) + 1}",
                    booking_status="BOOKED",
                    booking_date=day,
                    business_date=day,
                    settlement_date=(day + timedelta(days=2)).isoformat(),
                    instrument_id=security.instrument_id,
                    instrument_name=security.name,
                    isin=security.isin,
                    wkn=security.wkn,
                    quantity=quantity,
                    quantity_unit="pieces",
                    execution_price=price,
                    execution_price_currency="EUR",
                    transaction_value=_money(quantity * price),
                    transaction_value_currency="EUR",
                    direction="IN",
                    type=type_,
                )
            )

        for year, month in _months(today - timedelta(days=365), today):
            day = _weekday(_month_day(year, month, 2))
            if day > today:
                continue
            factor = Decimal(rng.randint(880, 1000)) / 1000
            movement(day, world, Decimal(150), _money(world.price * factor))
            movement(day, emerging, Decimal(50), _money(emerging.price * factor))
        self._apple_buy = _weekday(today - timedelta(days=21))
        movement(self._apple_buy, apple, Decimal("1029.00"), Decimal("205.80"))
        movements.sort(key=lambda tx: tx.booking_date or today, reverse=True)
        self._depot_transactions = tuple(movements)

        created = today - timedelta(days=2)
        self._orders = (
            Order(
                id="demo-order-1",
                depot_id=DEPOT_ID,
                instrument_id=sap.instrument_id,
                instrument_name=sap.name,
                isin=sap.isin,
                wkn=sap.wkn,
                side="BUY",
                type="LIMIT",
                status="OPEN",
                quantity=Decimal(10),
                quantity_unit="pieces",
                open_quantity=Decimal(10),
                executed_quantity=Decimal(0),
                limit=Decimal("225.00"),
                limit_currency="EUR",
                expected_value=Decimal("2250.00"),
                expected_value_currency="EUR",
                venue_id="demo-venue-xetra",
                created_at=f"{created.isoformat()}T09:14:03+02:00",
                validity_type="GTD",
                validity=_month_day(today.year, today.month, 31) if today.day < 25 else today + timedelta(days=14),
                best_execution=False,
                settlement_account_id=GIRO_ID,
            ),
            Order(
                id="demo-order-2",
                depot_id=DEPOT_ID,
                instrument_id=apple.instrument_id,
                instrument_name=apple.name,
                isin=apple.isin,
                wkn=apple.wkn,
                side="BUY",
                type="MARKET",
                status="EXECUTED",
                quantity=Decimal(5),
                quantity_unit="pieces",
                open_quantity=Decimal(0),
                executed_quantity=Decimal(5),
                expected_value=Decimal("1029.00"),
                expected_value_currency="EUR",
                venue_id="demo-venue-tradegate",
                created_at=f"{self._apple_buy.isoformat()}T10:02:41+02:00",
                validity_type="GFD",
                validity=self._apple_buy,
                best_execution=True,
                settlement_account_id=GIRO_ID,
                executions=(
                    Execution(
                        id="demo-exec-1",
                        number=1,
                        quantity=Decimal(5),
                        quantity_unit="pieces",
                        price=Decimal("205.80"),
                        currency="EUR",
                        timestamp=f"{self._apple_buy.isoformat()}T10:02:44+02:00",
                    ),
                ),
            ),
        )

    def _build_documents(self):
        today = self._today
        last_month_end = today.replace(day=1) - timedelta(days=1)
        last_month_start = last_month_end.replace(day=1)
        statement_day = _weekday(today.replace(day=1) + timedelta(days=1))
        if statement_day > today:
            statement_day = today
        bookings = [
            tx
            for tx in reversed(self._transactions[GIRO_ID])
            if tx.booking_date and last_month_start <= tx.booking_date <= last_month_end
        ]
        statement = [
            f"comdirect bank AG - Finanzreport {DEMO_LABEL}",
            f"{HOLDER}, Musterweg 12, 12345 Musterstadt",
            f"Girokonto 0123456700, IBAN {GIRO_IBAN}",
            f"Zeitraum {last_month_start:%d.%m.%Y} bis {last_month_end:%d.%m.%Y}",
            "",
            *(
                f"{tx.booking_date:%d.%m.%Y}  {(tx.counterparty.holder_name if tx.counterparty else '') or ''}"
                f"  {tx.purpose or ''}  {_de(tx.amount or Decimal(0))} EUR"
                for tx in bookings
            ),
            "",
            f"Kontostand am {today:%d.%m.%Y}: {_de(self._accounts[GIRO_ID].balance or Decimal(0))} EUR",
            "Synthetische Demo-Daten, keine echten Kontoinformationen.",
        ]
        apple = SECURITIES[3]
        apple_buy = [
            f"Wertpapierabrechnung Kauf {DEMO_LABEL}",
            f"{HOLDER}, Depot 0123456700",
            f"Handelstag {self._apple_buy:%d.%m.%Y}, Handelsplatz Tradegate",
            f"{apple.name}, ISIN {apple.isin}, WKN {apple.wkn}",
            "Stück 5 zu 205,80 EUR",
            "Kurswert 1.029,00 EUR",
            "Provision 3,90 EUR",
            "Ausmachender Betrag 1.032,90 EUR zu Lasten Konto 0123456700",
            "Synthetische Demo-Daten, keine echten Kontoinformationen.",
        ]
        dividend_day = _weekday(today - timedelta(days=163))
        dividend = [
            f"Dividendengutschrift {DEMO_LABEL}",
            f"{HOLDER}, Depot 0123456700",
            "Allianz SE, ISIN DE0008404005, WKN 840400",
            "Bestand 30 Stück, Dividende 15,40 EUR je Stück",
            "Bruttobetrag 462,00 EUR",
            "Kapitalertragsteuer und Solidaritätszuschlag: 0,00 EUR (Freistellungsauftrag)",
            "Gutschrift 462,00 EUR auf Konto 0123456700",
            "Synthetische Demo-Daten, keine echten Kontoinformationen.",
        ]
        tax_year = today.year - 1 if _weekday(date(today.year, 2, 14)) <= today else today.year - 2
        tax_day = _weekday(date(tax_year + 1, 2, 14))
        tax = [
            f"Jahressteuerbescheinigung {tax_year} {DEMO_LABEL}",
            f"{HOLDER}, Musterweg 12, 12345 Musterstadt",
            f"Kapitalerträge {tax_year}: 1.284,37 EUR",
            "davon Gewinne aus Aktienveräußerungen: 0,00 EUR",
            "Freistellungsauftrag in Anspruch genommen: 1.000,00 EUR",
            "Kapitalertragsteuer: 71,22 EUR",
            "Solidaritätszuschlag: 3,91 EUR",
            "Synthetische Demo-Daten, keine echten Kontoinformationen.",
        ]
        offer_day = today - timedelta(days=9)
        offer = [
            "Ab dem nächsten Monat gelten neue Zinsen für Ihr Tagesgeld PLUS-Konto.",
            "Dies ist eine Demo-Nachricht ohne echten Inhalt.",
        ]
        documents = [
            (
                "demo-doc-1",
                f"Finanzreport Nr. {last_month_end.month} per {last_month_end:%d.%m.%Y} {DEMO_LABEL}",
                statement_day,
                "application/pdf",
                False,
                False,
                statement,
            ),
            ("demo-doc-2", f"Neue Tagesgeld-Konditionen {DEMO_LABEL}", offer_day, "text/html", True, True, offer),
            (
                "demo-doc-3",
                f"Wertpapierabrechnung Kauf Apple Inc. {DEMO_LABEL}",
                self._apple_buy + timedelta(days=1),
                "application/pdf",
                False,
                True,
                apple_buy,
            ),
            (
                "demo-doc-4",
                f"Dividendengutschrift Allianz SE {DEMO_LABEL}",
                dividend_day,
                "application/pdf",
                False,
                True,
                dividend,
            ),
            (
                "demo-doc-5",
                f"Jahressteuerbescheinigung {tax_year} {DEMO_LABEL}",
                tax_day,
                "application/pdf",
                False,
                True,
                tax,
            ),
        ]
        documents.sort(key=lambda d: d[2], reverse=True)
        self._documents: dict[str, _DemoDocument] = {
            doc_id: _DemoDocument(
                Document(
                    id=doc_id,
                    name=name,
                    date_creation=day.isoformat(),
                    mime_type=mime_type,
                    advertisement=advertisement,
                    already_read=already_read,
                ),
                tuple(lines),
            )
            for doc_id, name, day, mime_type, advertisement, already_read, lines in documents
        }
