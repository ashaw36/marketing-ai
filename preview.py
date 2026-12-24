"""Separate offline workspace. Never load production config, credentials, or customer data."""
import os
from pathlib import Path

if __name__=='__main__':
    allowed={'PATH','SYSTEMROOT','TEMP','TMP','WINDIR','USERPROFILE','APPDATA','LOCALAPPDATA',
             'PROGRAMDATA','COMSPEC','SYSTEMDRIVE','PATHEXT','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS'}
    for key in list(os.environ):
        if key.upper() not in allowed:del os.environ[key]
    os.environ.update(PYTHON_DOTENV_DISABLED='1',FLOW_PREVIEW='1',PORT='8766',
                      FLOW_DATA=str(Path(__file__).resolve().parent/'preview-data'),
                      FLOW_LOCAL='0',FLOW_WORKER='0')
    import launch
    launch.main()
