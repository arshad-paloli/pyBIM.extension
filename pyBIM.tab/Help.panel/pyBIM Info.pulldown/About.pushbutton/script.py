# -*- coding: utf-8 -*-
from pyrevit import forms

__title__ = "About pyBIM"
__author__ = "Arshad Paloli"
__version__ = "1.2.0"

def show_about():
    about_text = (
        "pyBIM Automation Extension\n\n"
        "Version: {ver}\n"
        "Developer: {author}\n\n"
        "This extension provides Revit modeling automation tools "
        "designed to streamline BIM workflows and architectural sheet management."
    ).format(ver=__version__, author=__author__)
    
    forms.alert(about_text, title="About pyBIM")

if __name__ == '__main__':
    show_about()