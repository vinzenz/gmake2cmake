#!/usr/bin/env python3
import os
import time
import argparse
import requests
import logging
from pathlib import Path

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

GITHUB_API_URL = "https://api.github.com"

def get_headers(token):
    return {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
    }

def search_repositories(query, token, limit=100):
    """
    Search for repositories using GitHub API.
    """
    url = f"{GITHUB_API_URL}/search/repositories"
    params = {
        "q": query,
        "sort": "stars",
        "order": "desc",
        "per_page": 100
    }

    repos = []
    page = 1

    while len(repos) < limit:
        params["page"] = page
        response = requests.get(url, headers=get_headers(token), params=params)

        if response.status_code == 403:
            logger.warning("Rate limit hit. Sleeping for 60 seconds...")
            time.sleep(60)
            continue
        elif response.status_code != 200:
            logger.error(f"Error searching repositories: {response.text}")
            break

        data = response.json()
        items = data.get("items", [])
        if not items:
            break

        repos.extend(items)
        logger.info(f"Found {len(items)} repositories on page {page}. Total: {len(repos)}")
        page += 1
        time.sleep(1) # Be nice to the API

    return repos[:limit]

def download_file(repo_full_name, file_path, token):
    """
    Download a raw file from a repository.
    """
    url = f"{GITHUB_API_URL}/repos/{repo_full_name}/contents/{file_path}"
    response = requests.get(url, headers=get_headers(token))

    if response.status_code == 200:
        content = response.json()
        if content.get("encoding") == "base64":
            import base64
            return base64.b64decode(content["content"]).decode("utf-8", errors="ignore")
    return None

def main():
    parser = argparse.ArgumentParser(description="Scrape GitHub for Makefile and CMakeLists.txt pairs")
    parser.add_argument("--token", required=True, help="GitHub API Token")
    parser.add_argument("--output-dir", default="tools/ml/data/raw", help="Output directory")
    parser.add_argument("--limit", type=int, default=100, help="Max number of repositories to scan")

    args = parser.parse_args()

    output_path = Path(args.output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    # Search for repositories that likely have C/C++ code and might be migrating
    query = "language:C language:C++ topic:makefile topic:cmake"
    logger.info(f"Searching for repositories with query: '{query}'...")

    repos = search_repositories(query, args.token, args.limit)

    count = 0
    for repo in repos:
        repo_name = repo["full_name"]
        safe_name = repo_name.replace("/", "_")

        # Check for both files in root
        logger.info(f"Checking {repo_name}...")

        makefile_content = download_file(repo_name, "Makefile", args.token)
        if not makefile_content:
            # Try lowercase
            makefile_content = download_file(repo_name, "makefile", args.token)

        if not makefile_content:
            continue

        cmake_content = download_file(repo_name, "CMakeLists.txt", args.token)

        if makefile_content and cmake_content:
            save_dir = output_path / safe_name
            save_dir.mkdir(exist_ok=True)

            with open(save_dir / "Makefile", "w") as f:
                f.write(makefile_content)

            with open(save_dir / "CMakeLists.txt", "w") as f:
                f.write(cmake_content)

            logger.info(f"Saved pair for {repo_name}")
            count += 1

        time.sleep(0.5)

    logger.info(f"Finished. Downloaded {count} pairs.")

if __name__ == "__main__":
    main()
