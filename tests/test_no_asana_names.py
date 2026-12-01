import os
import sys
sys.path.insert(0, os.path.abspath('.'))
import django
import re

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.template.loader import render_to_string

def test_template_no_asana_names():
    templates_to_check = [
        'scoring/rhythmic_pair_d.html',
        'scoring/artistic_pair_d.html',
        'scoring/artistic_single_d.html',
        'scoring/traditional_d.html',
        'scoring/traditional_d_final.html',
        'scoring/evaluator.html',
        'scoring/evaluator_reference.html',
        'scoring/judge_my_scores.html',
    ]

    for tmpl in templates_to_check:
        full_path = os.path.join('templates', tmpl)
        with open(full_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # Check for forbidden variables or patterns
        forbidden_patterns = [
            r'\{\{\s*current_item\.name',
            r'\{\{\s*pose_a\.declared_name',
            r'\{\{\s*pose_b\.declared_name',
            r'\{\{\s*itm\.name',
            r'\{\{\s*a\.name',
            r'Vrikshasana',
            r'Tree Pose',
            r'Tadasana',
            r'Padmasana',
            r'Bhujangasana',
            r'Paschimottanasana',
        ]

        found = []
        for pat in forbidden_patterns:
            matches = re.findall(pat, content, re.IGNORECASE)
            if matches:
                found.append(pat)

        if found:
            print(f"FAILED {tmpl}: found forbidden patterns {found}")
            assert False, f"{tmpl} contains forbidden patterns: {found}"
        else:
            print(f"PASSED {tmpl}: No asana names found")

if __name__ == '__main__':
    test_template_no_asana_names()
    print("ALL SCORING TEMPLATES CHECKED: NO ASANA NAMES FOUND!")
