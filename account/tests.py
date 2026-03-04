import requests
from bs4 import BeautifulSoup

# URL of the Google Messages for Web page
url = "https://messages.google.com/web/conversations"

# Assume you have already logged in and the session is active
# Using requests.Session() to maintain the session
session = requests.Session()

# Make a GET request to the URL
response = session.get(url)

# Parse the HTML content
soup = BeautifulSoup(response.content, 'html.parser')

# Extract messages (Note: the actual tags and classes would depend on the webpage structure)
messages = soup.find_all('div', class_='message-text')  # This is just a placeholder

# Print the messages
for message in messages:
    print(message.get_text())
