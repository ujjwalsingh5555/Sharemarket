from django.db import models


class StockSignal(models.Model):
    symbol = models.CharField(max_length=50)
    price = models.FloatField()
    signal = models.CharField(max_length=20)
    reason = models.TextField()
    stop_loss = models.FloatField(null=True, blank=True)
    target = models.FloatField(null=True, blank=True)
    entry = models.FloatField(null=True, blank=True)
    target2 = models.FloatField(null=True, blank=True)
    confidence = models.CharField(max_length=16, default="low")
    prob_hit_target = models.FloatField(default=0.0)
    expected_move_bps = models.FloatField(default=0.0)
    reason_codes = models.JSONField(default=list)
    model_version = models.CharField(max_length=64, default="rules_v2")
    data_source = models.CharField(max_length=64, default="Yahoo Finance")
    created_at = models.DateTimeField(auto_now_add=True)


class Instrument(models.Model):
    broker_symbol = models.CharField(max_length=64, unique=True)
    exchange = models.CharField(max_length=8, default="NSE")
    segment = models.CharField(max_length=16, default="CASH")
    tradingsymbol = models.CharField(max_length=64)
    lot_size = models.IntegerField(default=1)
    tick_size = models.DecimalField(max_digits=10, decimal_places=4, default=0.05)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.broker_symbol


class SignalSnapshot(models.Model):
    SIGNALS = [("BUY", "BUY"), ("SELL", "SELL"), ("AVOID", "AVOID")]

    instrument = models.ForeignKey(Instrument, on_delete=models.CASCADE)
    ts = models.DateTimeField(db_index=True)
    signal = models.CharField(max_length=8, choices=SIGNALS)
    entry = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    stop = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    target1 = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    target2 = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    prob_hit_target = models.FloatField(default=0.0)
    expected_move_bps = models.FloatField(default=0.0)
    confidence = models.CharField(max_length=16, default="low")
    reason_codes = models.JSONField(default=list)
    model_version = models.CharField(max_length=64, default="rules_v2")
    data_source = models.CharField(max_length=64, default="Yahoo Finance")

    class Meta:
        indexes = [models.Index(fields=["instrument", "ts"])]
