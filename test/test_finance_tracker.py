import sys
from pathlib import Path

def test_finance_tracker():
    tracker_dir = Path(__file__).parent.parent / "tools" / "finance_tracker"
    sys.path.insert(0, str(tracker_dir))
    
    try:
        from tool import FinanceTrackerTool
        t = FinanceTrackerTool()
        print("FinanceTrackerTool initialized successfully.")
        
        # Test help command
        import asyncio
        help_out = asyncio.run(t.execute([], "TestAgent"))
        print("\n--- HELP OUTPUT ---")
        print(help_out)
        print("-------------------\n")
        
        # Test main dashboard
        main_out = asyncio.run(t.execute(["main"], "TestAgent"))
        print("\n--- MAIN OUTPUT ---")
        print(main_out[:500] + "..." if len(main_out) > 500 else main_out)
        print("-------------------\n")
        
        print("SUCCESS: Python FinanceTracker port is functioning.")
    except Exception as e:
        import traceback
        print(f"FAILED: {e}")
        traceback.print_exc()

if __name__ == "__main__":
    test_finance_tracker()
