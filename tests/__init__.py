from tests.hermetic_env import refuse_to_find_a_dotenv

refuse_to_find_a_dotenv()  # before anything imports the app: crawl4ai's own load_dotenv() would find the project's .env (pattern 184)
