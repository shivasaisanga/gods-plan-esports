from app.extensions import db
from .base import Base


class Payment(Base):
    __tablename__ = "payments"
    registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id"), nullable=False, index=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id"), nullable=False, index=True)
    razorpay_order_id = db.Column(db.String(64), unique=True, nullable=False)
    razorpay_payment_id = db.Column(db.String(64), unique=True)
    razorpay_signature = db.Column(db.String(128))
    amount = db.Column(db.Integer, nullable=False)  # paise
    currency = db.Column(db.String(3), default="INR", nullable=False)
    status = db.Column(db.String(14), default="created", nullable=False, index=True)  # created/paid/failed/refunded/partially_refunded
    receipt_no = db.Column(db.String(40), unique=True)
    mode = db.Column(db.String(5), default="test")
    paid_at = db.Column(db.DateTime)
    error = db.Column(db.String(255))
    registration = db.relationship("TournamentRegistration", backref="payments")
    user = db.relationship("User")
    tournament = db.relationship("Tournament")
    refunds = db.relationship("Refund", back_populates="payment")

    @property
    def rupees(self):
        return self.amount / 100

    @property
    def refunded_amount(self):
        return sum(r.amount for r in self.refunds if r.status in ("processing", "processed"))


class Refund(Base):
    __tablename__ = "refunds"
    payment_id = db.Column(db.String(36), db.ForeignKey("payments.id"), nullable=False, index=True)
    amount = db.Column(db.Integer, nullable=False)  # paise
    razorpay_refund_id = db.Column(db.String(64), unique=True)
    status = db.Column(db.String(12), default="pending", nullable=False)  # pending/processing/processed/failed
    reason = db.Column(db.String(255))
    processed_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    error = db.Column(db.String(255))
    payment = db.relationship("Payment", back_populates="refunds")


class PaymentWebhook(Base):
    __tablename__ = "payment_webhooks"
    event_id = db.Column(db.String(80), unique=True, nullable=False)
    event = db.Column(db.String(60))
    payload = db.Column(db.JSON)
    processed = db.Column(db.Boolean, default=False, nullable=False)
    outcome = db.Column(db.String(120))


class PrizeDistribution(Base):
    __tablename__ = "prize_distributions"
    __table_args__ = (db.UniqueConstraint("tournament_id", "placement", name="uq_prize_placement"),)
    tournament_id = db.Column(db.String(36), db.ForeignKey("tournaments.id", ondelete="CASCADE"), nullable=False, index=True)
    placement = db.Column(db.Integer, nullable=False)
    label = db.Column(db.String(40))
    amount = db.Column(db.Integer, default=0, nullable=False)  # INR
    registration_id = db.Column(db.String(36), db.ForeignKey("tournament_registrations.id"))
    status = db.Column(db.String(20), default="pending", nullable=False)  # pending/claim_requested/under_verification/approved/processing/paid/rejected
    published = db.Column(db.Boolean, default=False, nullable=False)
    tournament = db.relationship("Tournament")
    registration = db.relationship("TournamentRegistration")
    claims = db.relationship("PrizeClaim", back_populates="distribution", order_by="PrizeClaim.created_at")


class PrizeClaim(Base):
    __tablename__ = "prize_claims"
    distribution_id = db.Column(db.String(36), db.ForeignKey("prize_distributions.id"), nullable=False, index=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    upi_id = db.Column(db.String(80), nullable=False)
    identity_verified = db.Column(db.Boolean, default=False, nullable=False)
    status = db.Column(db.String(20), default="claim_requested", nullable=False)
    note = db.Column(db.String(255))
    reviewed_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    distribution = db.relationship("PrizeDistribution", back_populates="claims")
    user = db.relationship("User", foreign_keys=[user_id])
    transactions = db.relationship("PrizeTransaction", back_populates="claim")


class PrizeTransaction(Base):
    __tablename__ = "prize_transactions"
    claim_id = db.Column(db.String(36), db.ForeignKey("prize_claims.id"), nullable=False, index=True)
    reference = db.Column(db.String(80), unique=True)
    amount = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(12), default="processing", nullable=False)
    paid_by = db.Column(db.String(36), db.ForeignKey("users.id"))
    paid_at = db.Column(db.DateTime)
    claim = db.relationship("PrizeClaim", back_populates="transactions")
