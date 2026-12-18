"""Diagnosis package for D-PPG Manager."""
from .classifier import classify_channel, classify_pump, tourniquet_comparison, VenousGrade
from .text_generator import generate_diagnosis
