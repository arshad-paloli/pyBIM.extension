# -*- coding: utf-8 -*-
"""ISO 19650 constants and configuration for Architectural Workflows"""

ISO_FIELDS = {
    'ProjectNumber': 'ISO_ProjectNumber',
    'Originator': 'ISO_Originator',
    'Volume': 'ISO_Volume',
    'Level': 'ISO_Level',
    'Type': 'ISO_Type',
    'Role': 'ISO_Role',
    'Classification': 'ISO_Classification',
    'Status': 'ISO_Status',
    'Revision': 'ISO_Revision'
}

CDE_STRUCTURE = {
    '01_WIP': ['ARC', 'STR', 'MEP'],
    '02_Shared': ['Models', 'Drawings', 'Coordination'],
    '03_Published': ['IFC', 'Construction_Drawings', 'Schedules'],
    '04_Archive': ['Superseded']
}

DISCIPLINE_CODES = {
    'ARC': 'Architectural',
    'STR': 'Structural',
    'MEP': 'Mechanical, Electrical, Plumbing'
}