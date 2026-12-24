"""Single-use text worker. All prompt data is passed on stdin."""
import json
import sys
import intelligence

if __name__=='__main__':
    try:
        result = intelligence.generate(*json.load(sys.stdin.buffer))
    except (ValueError,RuntimeError) as error:
        result = {'error':str(error)[:240]}
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode())
