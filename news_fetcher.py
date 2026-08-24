"""
news_fetcher.py
Fetches market-relevant news headlines using NewsAPI free tier.
"""

import requests
import config


def get_market_news(max_articles=5):
    """
    Fetch top news headlines relevant to Indian stock markets.
    Uses NewsAPI free tier - 100 requests/day limit.
    Restricted to trusted Indian financial news domains for relevance.
    """
    try:
        url = "https://newsapi.org/v2/everything"
        params = {
            "q": "\"Nifty 50\" OR \"Sensex\" OR \"RBI\" OR \"Indian stock market\" OR \"FII\" OR \"Nifty Bank\"",
            "domains": "moneycontrol.com,economictimes.indiatimes.com,livemint.com,business-standard.com,ndtv.com,cnbctv18.com",
            "language": "en",
            "sortBy": "relevancy",
            "pageSize": max_articles,
            "apiKey": config.NEWS_API_KEY
        }

        response = requests.get(url, params=params, timeout=10)
        data = response.json()

        if data.get("status") != "ok":
            print(f"NewsAPI error: {data.get('message')}")
            return []

        articles = []
        for article in data.get("articles", []):
            articles.append({
                "title": article["title"],
                "source": article["source"]["name"],
                "published": article["publishedAt"],
                "url": article["url"]
            })

        return articles

    except Exception as e:
        print(f"Error fetching news: {e}")
        return []


def format_news_for_prompt(articles):
    """Format news articles into a clean string for the AI prompt."""
    if not articles:
        return "No major news found."

    formatted = []
    for i, article in enumerate(articles, 1):
        formatted.append(f"{i}. {article['title']} ({article['source']})")

    return "\n".join(formatted)


if __name__ == "__main__":
    news = get_market_news()
    print(format_news_for_prompt(news))
