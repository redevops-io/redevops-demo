"""Who the suite approves gates as (kernel >= v0.7.0 records an approval only from an authenticated principal).

A person at the demo's terminal, issued by the kernel's authentication layer for the default tenant. The missions the
suite approves by hand carry no tenant; the isolated-demo driver approves as its own preauthorization principal.
"""
from demo_common.authority import operator_principal

APPROVER = operator_principal("demo-test-approver", "default", method="demo-local")
