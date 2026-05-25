package demo.ui_base;

import org.openqa.selenium.WebDriver;

public class BasePage {
    protected WebDriver driver;
    public BasePage(WebDriver driver) { this.driver = driver; }
    public void waitForPageReady() { }
}
