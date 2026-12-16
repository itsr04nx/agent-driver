#!/usr/bin/env python3
"""
Wissen Interview Transcript Downloader

This script automates the process of downloading interview transcripts from the Wissen platform
using Microsoft OAuth authentication.

Features:
- Launches the browser and authenticates with Microsoft
- Navigates to the interview transcript page
- Uses Tampermonkey script to download the transcript
- Saves the transcript to the workspace

Usage:
  python wissen_transcript_downloader.py --target "Interview for [Candidate Name] R1 Python [GUID]"
"""

import os
import sys
import time
import json
import argparse
import subprocess
from pathlib import Path
from typing import Optional, Dict, Any

import sqlite3
import asyncio
from browser_use import Browser, Repl

# Configuration
PROFILE = "/config/agent-driver/profiles/firefox-auth"
CHROME_EXEC = "/config/agent-driver/browsers/chromium-1259/chrome-linux-arm64/chrome"
DOWNLOADS = "/config/Downloads"
WORKSPACE = "/home/ubuntu/Workspace"
SCRIPTS = "/config/agent-driver/scripts"

def update_session_timestamp():
    """Update the session last seen timestamp in the gateway database"""
    try:
        conn = sqlite3.connect("/home/ubuntu/Workspace/browser/data/gateway.db")
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE sessions SET last_seen=? WHERE username='rohan'",
            (int(time.time()),)
        )
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Warning: Could not update session timestamp - {e}")

def launch_browser() -> Browser:
    """Launch the browser with the configured profile"""
    print("Launching browser with authenticated profile...")
    browser = Browser(
        "firefox",
        headless=True,
        executable_path=CHROME_EXEC,
        user_data_dir=PROFILE,
        accept_downloads=True,
        downloads_path=DOWNLOADS,
    )
    return browser

def wait_for_page(browser: Browser, page: str, timeout: int = 60) -> bool:
    """Wait for a specific page state or URL"""
    print(f"Waiting for page: {page} (timeout: {timeout}s)")
    state = {}
    for i in range(timeout):
        try:
            info = page.evaluate(
                """
                () => ({
                    title: document.title,
                    url: location.href,
                    textLen: (document.body.innerText||'').length,
                    hasContent: !!document.querySelector('body'),
                    tail: (document.body.innerText||'').slice(-200)
                })
                """
            )
        except Exception as e:
            info = {"error": str(e)[:200]}
        
        state = info
        print(f"t={i+1}s: {json.dumps(info)}")
        
        if info.get("url", "").startswith(page):
            if info.get("hasContent", False):
                print(f"Page loaded successfully: {info['title']}")
                return True
        
        time.sleep(1)
    
    print(f"Timeout waiting for page: {page}")
    return False

def get_tampermonkey_script() -> str:
    """Read the Tampermonkey script from storage"""
    script_path = SCRIPTS + "/sharepoint_transcript_downloader.user.js"
    with open(script_path, "r", encoding="utf-8") as f:
        return f.read()

def download_transcript(browser: Browser, transcript_url: str, target_name: str) -> bool:
    """Download the transcript from the SharePoint Stream page"""
    print(f"Opening transcript URL: {transcript_url}")
    
    # Add the script to the page
    page = browser.pages[0]
    script = get_tampermonkey_script()
    wrapped_script = f"""
    (() => {{
      if (!/^https:\\/\\/[^/]+\\.sharepoint\\.com\\/.*\\/stream\\.aspx/i.test(location.href)) return;
      function run() {{
        try {{
%s
        }} catch(e) {{ window.__tm_err = String(e && e.stack || e); }}
        setInterval(() => {{
          try {{ if (document.body) {{ const d=document.createElement('span'); d.style.display='none'; document.body.appendChild(d); d.remove(); }} } catch(e) {{}} }, 2000);
      }}
      if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run, {{once:true}});
      else run();
    }})()
    """ % script
    
    page.context.add_init_script(wrapped_script)
    
    # Navigate to the transcript page
    page.goto(transcript_url, wait_until="domcontentloaded", timeout=60000)
    
    # Wait for the script to inject the download buttons
    print("Waiting for Tampermonkey script to inject download buttons...")
    for i in range(30):
        page.wait_for_timeout(2000)
        try:
            info = page.evaluate("""
            () => {{
                const btn = document.querySelector('button[aria-label="Download Text"]');
                return {{
                    hasButton: !!btn,
                    url: location.href,
                    title: document.title,
                    tail: (document.body.innerText||'').slice(-200)
                }}
            }}
            """)
        except Exception as e:
            info = {"error": str(e)[:200]}
        
        if info.get("hasButton", False):
            print("Download button found")
            break
    
    if not info.get("hasButton", False):
        print("Error: Download button not found")
        return False
    
    # Click the download button
    print("Clicking Download Text button...")
    with page.expect_download(timeout=90000) as download_info:
        btn = page.locator('button[aria-label="Download Text"]').first
        btn.click(timeout=10000)
    
    download = download_info.value
    filename = download.suggested_filename
    
    # Save the file
    print(f"Saving transcript: {filename}")
    download.save_as(os.path.join(DOWNLOADS, filename))
    
    # Verify file exists and has content
    file_path = os.path.join(DOWNLOADS, filename)
    if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
        print(f"Successfully downloaded: {filename}")
        return True
    else:
        print("Error: Downloaded file is empty or not found")
        return False

def main():
    """Main function to run the transcript downloader"""
    parser = argparse.ArgumentParser(description="Wissen Interview Transcript Downloader")
    parser.add_argument(
        "--target",
        required=True,
        help="Target chat title to download transcript from",
    )
    args = parser.parse_args()
    
    try:
        # Update session timestamp before starting
        update_session_timestamp()
        
        # Launch browser
        browser = launch_browser()
        
        # Wait for Teams to load
        wait_for_page(browser, "https://teams.cloud.microsoft/", 30)
        
        # Navigate to the chat
        print(f"Navigating to chat: {args.target}")
        page = browser.pages[0]
        page.goto("https://teams.cloud.microsoft/", wait_until="domcontentloaded", timeout=60000)
        
        # Find and click the chat item
        chat_selector = page.evaluate(f"""
        (target) => {{
            const items = [...document.querySelectorAll('[role=\"treeitem\"]')];
            const exact = items.findIndex(e => (e.innerText||'').trim() === target);
            return {{
                found: exact >= 0,
                index: exact,
                items: items.map((e,i) => ({i, text:(e.innerText||'').trim().slice(0,120)}))
            }}
        }}
        """, args.target)
        
        if not chat_selector.get("found", False):
            print(f"Error: Could not find chat: {args.target}")
            return False
        
        # Click on the chat item
        print(f"Clicking chat item with index: {chat_selector['index']}")
        page.locator('[role="treeitem"]').nth(chat_selector["index"]).click(timeout=10000)
        
        # Wait for chat page to load
        wait_for_page(browser, "Chat |", 30)
        
        # Click on View recap button
        print("Clicking View recap button...")
        recap_btn = page.locator('button[aria-label="View recap"]').first
        recap_btn.click(timeout=5000)
        
        # Wait for recap pane to load
        wait_for_page(browser, "Recap", 20)
        
        # Click Watch in browser button
        print("Clicking Watch in browser button...")
        watch_btn = page.locator('button[aria-label="Watch in browser"]').first
        watch_btn.click(timeout=5000)
        
        # Wait for stream page to load
        wait_for_page(browser, "stream.aspx", 20)
        
        # Get the transcript URL from the page title
        page_title = page.title()
        transcript_url = page.url
        
        # Download the transcript
        success = download_transcript(browser, transcript_url, args.target)
        
        # Copy to workspace if successful
        if success:
            # Extract the GUID from the chat title
            guid = args.target.split("[")[1].split("]")[0]
            target_name_clean = args.target.split("[")[0].strip()
            
            workspace_path = f"{WORKSPACE}/{target_name_clean} R1 Python [{guid}].txt"
            os.makedirs(os.path.dirname(workspace_path), exist_ok=True)
            
            subprocess.run(
                ["docker", "cp", f"{DOWNLOADS}/{filename}", workspace_path],
                check=True
            )
            print(f"Copied to workspace: {workspace_path}")
        
        return success
        
    except Exception as e:
        print(f"Error: {str(e)}")
        return False
    finally:
        # Clean up
        if 'browser' in locals():
            browser.stop()
        update_session_timestamp()

if __name__ == "__main__":
    main()